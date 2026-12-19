#!/usr/bin/env python3
"""Extract Linux payloads or EDK2-MSM / Mu-Silicium UEFI BootShims from boot.img."""

import argparse
import hashlib
import json
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bootimg import ARM64_MAGIC, BootImageError, assert_raw_arm64_image, parse  # noqa: E402

FDT_MAGIC = b"\xd0\x0d\xfe\xed"
GZIP_MAGIC = b"\x1f\x8b"


def find_fdt(blob, at_start=False, at_end=False):
    """Return (offset, size) of a plausible FDT, optionally anchored."""
    best = None
    start = 0
    while True:
        i = blob.find(FDT_MAGIC, start)
        if i < 0:
            break
        if i + 8 <= len(blob):
            total = struct.unpack_from(">I", blob, i + 4)[0]
            ok = 0x30 <= total <= len(blob) - i
            if ok and at_start and i != 0:
                ok = False
            if ok and at_end and i + total != len(blob):
                ok = False
            if ok:
                best = (i, total)
        start = i + 1
    return best


def gunzip(blob):
    """Decompress consecutive gzip members and retain the non-gzip trailer."""
    remaining = bytes(blob)
    output = bytearray()
    members = 0
    while remaining.startswith(GZIP_MAGIC):
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            output.extend(d.decompress(remaining))
            output.extend(d.flush())
        except zlib.error as exc:
            raise BootImageError("invalid gzip stream in kernel blob: %s" % exc)
        if not d.eof:
            raise BootImageError("truncated gzip stream in kernel blob")
        members += 1
        remaining = d.unused_data
    if members == 0:
        raise BootImageError("kernel blob does not start with a gzip member")
    return bytes(output), remaining


def write(path, data):
    with open(path, "wb") as f:
        f.write(data)
    return {"path": path, "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


def _normalise_header_dtb(image):
    """Return the Android header's DTB as an exact FDT, or None."""
    blob = image.get("dtb", b"")
    if not blob:
        return None
    found = find_fdt(blob, at_start=True)
    if not found:
        raise BootImageError("Android boot header DTB does not contain an FDT at offset 0")
    off, size = found
    # Header dtb_size may include page padding, but it must not hide another
    # payload or stale bytes after the FDT.
    if any(blob[off + size:]):
        raise BootImageError("Android boot header DTB has non-zero bytes after its FDT")
    return blob[off:off + size]


def _find_payload_dtb(image, decompressed, trailing, compression, label):
    """Find and reconcile appended DTB and the independent v2 header DTB."""
    appended = None
    if trailing:
        found = find_fdt(trailing, at_start=True)
        if found is None:
            candidate = find_fdt(trailing)
            if candidate:
                off, size = candidate
                if any(trailing[:off]) or any(trailing[off + size:]):
                    raise BootImageError("%s has non-padding data around its appended DTB" % label)
                found = candidate
            elif any(trailing):
                raise BootImageError("%s has unrecognised data after its gzip stream" % label)
        if found:
            off, size = found
            if any(trailing[off + size:]):
                raise BootImageError("%s has non-zero bytes after its appended DTB" % label)
            appended = trailing[off:off + size]
    elif compression == "none":
        found = find_fdt(decompressed, at_end=True)
        if found is None:
            candidate = find_fdt(decompressed)
            if candidate:
                off, size = candidate
                if any(decompressed[off + size:]):
                    raise BootImageError("%s has non-padding bytes after its appended DTB" % label)
                found = candidate
        if found:
            off, size = found
            appended = decompressed[off:off + size]
            if any(decompressed[off + size:]):
                raise BootImageError("%s has data after its appended DTB" % label)
            decompressed = decompressed[:off]

    header_dtb = _normalise_header_dtb(image)
    if header_dtb and appended and header_dtb != appended:
        raise BootImageError(
            "%s contains different DTBs in the Android header and appended payload; "
            "refusing to choose one silently" % label)
    return decompressed, (header_dtb or appended)


def _decompress_kernel_blob(blob):
    if blob.startswith(GZIP_MAGIC):
        data, trailing = gunzip(blob)
        return data, trailing, "gzip"
    return bytes(blob), b"", "none"


def _decode_adr_x1(instruction):
    """Decode ADR X1, imm21 and return its signed PC-relative target offset."""
    if instruction & 0x9f00001f != 0x10000001:
        raise BootImageError(
            "UEFI BootShim entry is not the expected `adr x1, _Payload` instruction "
            "(0x%08x)" % instruction)
    immediate = (((instruction >> 5) & 0x7ffff) << 2) | ((instruction >> 29) & 0x3)
    if immediate & (1 << 20):
        immediate -= 1 << 21
    return immediate


def inspect_uefi_bootshim(payload):
    """Validate supported EDK2-MSM and Mu-Silicium BootShim layouts.

    EDK2-MSM stores its marker and FD metadata at 0x40/0x48/0x50 and
    branches to _Start at 0x58. Mu-Silicium's kernel-header variant instead
    stores FD_BASE/FD_SIZE in the ARM64 Image header at 0x08/0x10 and branches
    to _Start at 0x40. Both shims use ADR X1, _Payload at byte zero.
    """
    if len(payload) < 0x44:
        raise BootImageError("UEFI BootShim payload is shorter than its ARM64 header")
    if payload[0x38:0x3c] != ARM64_MAGIC:
        raise BootImageError("UEFI payload has no ARM64 magic at offset 0x38")

    instruction = struct.unpack_from("<I", payload, 0)[0]
    firmware_offset = _decode_adr_x1(instruction)
    if firmware_offset < 0x44 or (firmware_offset & 0xf) != 0:
        raise BootImageError("UEFI BootShim ADR target is not 16-byte aligned: 0x%x" %
                             firmware_offset)

    branch = struct.unpack_from("<I", payload, 4)[0]
    if branch & 0xfc000000 != 0x14000000:
        raise BootImageError("UEFI BootShim second instruction is not an unconditional B")
    branch_imm = branch & 0x03ffffff
    if branch_imm & (1 << 25):
        branch_imm -= 1 << 26
    start_offset = 4 + (branch_imm << 2)

    marker = payload[0x40:0x48]
    if marker == b"EDK2-MSM":
        # edk2-msm/tools/BootShim/BootShim.S layout.
        shim_variant = "EDK2-MSM"
        expected_start = 0x58
        firmware_base_offset = 0x48
        firmware_size_offset = 0x50
        if len(payload) < expected_start:
            raise BootImageError("EDK2-MSM BootShim header is truncated")
    elif start_offset == 0x40:
        # Project-Silicium/Mu-Silicium/BootShim/BootShim.S with
        # REQUIRES_KERNEL_HEADER=1. FD_BASE and FD_SIZE occupy the two
        # 64-bit fields at the beginning of the ARM64 Image header.
        shim_variant = "Mu-Silicium"
        expected_start = 0x40
        firmware_base_offset = 0x08
        firmware_size_offset = 0x10
        if len(payload) < 0x48:
            raise BootImageError("Mu-Silicium BootShim header is truncated")
        # The first instruction at _Start is `mov x4, x1` in BootShim.S.
        if struct.unpack_from("<I", payload, expected_start)[0] != 0xaa0103e4:
            raise BootImageError(
                "Mu-Silicium BootShim _Start does not begin with `mov x4, x1`")
    else:
        raise BootImageError(
            "UEFI payload is neither an EDK2-MSM BootShim nor a supported "
            "Mu-Silicium BootShim (expected _Start at 0x40 or 0x58)")

    if start_offset != expected_start or start_offset >= firmware_offset:
        raise BootImageError(
            "%s BootShim B instruction does not target _Start at 0x%x" %
            (shim_variant, expected_start))

    firmware_base = struct.unpack_from("<Q", payload, firmware_base_offset)[0]
    firmware_size = struct.unpack_from("<Q", payload, firmware_size_offset)[0]
    if firmware_base == 0 or firmware_base > 0xffffffffffffffff - firmware_size:
        raise BootImageError("UEFI BootShim has an invalid FD_BASE / UEFI_BASE")
    if firmware_size == 0 or (firmware_size & 0xf) != 0:
        raise BootImageError("UEFI_SIZE / FD_SIZE must be non-zero and 16-byte aligned")
    if firmware_offset > len(payload) or firmware_size > len(payload) - firmware_offset:
        raise BootImageError(
            "UEFI FD exceeds decompressed payload (offset 0x%x, size 0x%x, total 0x%x)" %
            (firmware_offset, firmware_size, len(payload)))
    firmware_end = firmware_offset + firmware_size
    if any(payload[firmware_end:]):
        raise BootImageError("unexpected non-zero data follows the UEFI FD")

    return {
        "bootshim_variant": shim_variant,
        "bootshim_payload_offset": firmware_offset,
        "uefi_base": firmware_base,
        "uefi_size": firmware_size,
        "uefi_marker": (marker.decode("ascii", "replace").rstrip("\x00")
                        if shim_variant == "EDK2-MSM" else "Mu-Silicium ARM64 header"),
        "uefi_fd_sha256": hashlib.sha256(payload[firmware_offset:firmware_end]).hexdigest(),
    }


def extract_uefi_boot(boot_path, out_dir, prefix="uefi"):
    """Extract a supported ARM64 BootShim+UEFI FD bundle and preserve its original DTB."""
    with open(boot_path, "rb") as f:
        image = parse(f.read())
    os.makedirs(out_dir, exist_ok=True)

    payload, trailing, compression = _decompress_kernel_blob(image["kernel"])
    payload, dtb = _find_payload_dtb(image, payload, trailing, compression, "UEFI boot image")
    details = inspect_uefi_bootshim(payload)
    result = {
        "source": boot_path,
        "header_version": image["version"],
        "page_size": image["page_size"],
        "compression": compression,
        "payload": write(os.path.join(out_dir, prefix + "-bootshim-fd.bin"), payload),
        **details,
    }
    if dtb:
        result["dtb"] = write(os.path.join(out_dir, prefix + ".dtb"), dtb)
    return result


def extract(boot_path, out_dir, prefix, stock=False):
    with open(boot_path, "rb") as f:
        image = parse(f.read())

    result = {"source": boot_path, "header_version": image["version"],
              "page_size": image["page_size"], "cmdline": image["cmdline"].decode("utf-8", "replace")}
    os.makedirs(out_dir, exist_ok=True)

    blob = image["kernel"]
    if stock and blob.startswith(GZIP_MAGIC):
        raise BootImageError("stock kernel is gzip-compressed; expected a raw ARM64 Image")
    data, trailing, compression = _decompress_kernel_blob(blob)
    result["compression"] = compression
    if stock:
        found = find_fdt(trailing, at_start=True) if trailing else None
        if found is None and compression == "none":
            found = find_fdt(data, at_end=True)
        if found:
            off, size = found
            src = trailing if trailing else data
            result["stock_dtb"] = write(os.path.join(out_dir, prefix + ".dtb"),
                                        src[off:off + size])
            if src is data:
                data = data[:off]
        assert_raw_arm64_image(data, "stock kernel")
        result["kernel"] = write(os.path.join(out_dir, prefix + "-kernel.img"), data)
        end = image["kernel_offset"] + image["kernel_size"]
        if image["ramdisk_size"]:
            end = image["ramdisk_offset"] + image["ramdisk_size"]
        result["boot"] = write(os.path.join(out_dir, prefix + "-boot.img"),
                               image["raw"][:end])
    else:
        data, dtb = _find_payload_dtb(image, data, trailing, compression, "Linux boot image")
        if dtb:
            result["dtb"] = write(os.path.join(out_dir, prefix + ".dtb"), dtb)
        assert_raw_arm64_image(data, "distro kernel")
        result["kernel"] = write(os.path.join(out_dir, prefix + "-Image"), data)

    if image["ramdisk_size"]:
        result["initrd"] = write(os.path.join(out_dir, prefix + "-initrd.img"),
                                 image["ramdisk"])
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--boot", required=True, help="boot image (or full partition dump)")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--prefix", default="payload", help="output file prefix")
    ap.add_argument("--stock", action="store_true",
                    help="stock kernel: require a raw ARM64 Image, no DTB split")
    ap.add_argument("--uefi", action="store_true",
                    help="extract an EDK2-MSM or Mu-Silicium BootShim + UEFI FD bundle")
    args = ap.parse_args()
    try:
        if args.uefi:
            result = extract_uefi_boot(args.boot, args.out, args.prefix)
        else:
            result = extract(args.boot, args.out, args.prefix, args.stock)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (BootImageError, OSError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
