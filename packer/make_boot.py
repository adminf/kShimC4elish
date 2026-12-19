#!/usr/bin/env python3
"""Build an elish kShimC boot image with Android, Linux and optional UEFI entries.

The UEFI option accepts an Android boot image whose kernel is an EDK2-MSM or
Mu-Silicium `BootShim.bin + UEFI.fd` bundle (optionally gzip-compressed, with
a DTB appended after the gzip member or stored in a v2 boot header).
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootimg  # noqa: E402
import manifest  # noqa: E402
import fdt  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_PACKER = os.environ.get("KSHIM_PACKER") or os.path.join(
    ROOT, "build", "packer",
    "MultiBootKernelPatcher" + (".exe" if os.name == "nt" else ""))
DEFAULT_PARTITION = 201326592  # elish boot_a/b, 192 MiB
AVB_RESERVE = 64 * 1024
DTB_MAGIC = b"\xd0\x0d\xfe\xed"


def die(msg):
    print("error: %s" % msg, file=sys.stderr)
    raise SystemExit(1)


def read(path, label):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        die("%s: %s" % (label, e))
    if not data:
        die("%s is empty: %s" % (label, path))
    return data


def validate_dtb(data, label):
    if len(data) < 8 or data[:4] != DTB_MAGIC:
        die("%s is not a flattened device tree" % label)
    try:
        fdt.Fdt.parse(data)
    except fdt.FdtError as exc:
        die("%s is invalid: %s" % (label, exc))


def patch_dtb(src, dst, bootargs, initrd_index):
    """Edit the Linux DTB /chosen; UEFI DTBs never pass through this function."""
    blob = read(src, "Linux DTB")
    try:
        tree = fdt.Fdt.parse(blob)
    except fdt.FdtError as e:
        die("%s: %s" % (src, e))
    tree.set("/chosen", "bootargs", bootargs.encode("utf-8") + b"\0")
    if initrd_index is not None:
        tree.set("/chosen", "kshim,initrd-entry", int(initrd_index).to_bytes(4, "big"))
    else:
        tree.delete("/chosen", "kshim,initrd-entry")
    for prop in ("linux,initrd-start", "linux,initrd-end"):
        tree.delete("/chosen", prop)
    tree.write(dst)

    with open(dst, "rb") as f:
        check = fdt.Fdt.parse(f.read())
    got = check.get("/chosen", "bootargs")
    if got != bootargs.encode("utf-8") + b"\0":
        die("Linux DTB /chosen bootargs mismatch: %r" % got)


def write_config(path, args, staged):
    blocks = [
        "[Pack]",
        "Shim = %s" % args.runtime,
        "Output = %s" % staged["packed"],
        "Default = %s" % args.default_section,
        "Timeout = %d" % args.timeout_ms,
        "",
        "[Image-00]",
        "Name = Android",
        "Path = %s" % staged["android"],
        "Type = Linux",
        "BaseImage = true",
        "Align = 21",
        "",
        "[Image-01]",
        "Name = Linux",
        "Path = %s" % staged["linux"],
        "Type = Linux",
        "BaseImage = false",
        "Align = 21",
    ]
    if staged.get("dtb"):
        blocks += [
            "DeviceTreeBlob = Image-02",
            "",
            "[Image-02]",
            "Name = %s" % (os.path.splitext(os.path.basename(staged["dtb"]))[0] + "-dtb"),
            "Path = %s" % staged["dtb"],
            "Type = DTB",
            "BaseImage = false",
            "Align = 3",
            "",
        ]
    if staged.get("initrd"):
        blocks += [
            "[Image-03]",
            "Name = initrd",
            "Path = %s" % staged["initrd"],
            "Type = Blob",
            "BaseImage = false",
            "Align = 12",
            "",
        ]
    if staged.get("uefi"):
        blocks += [
            "[Image-04]",
            "Name = UEFI",
            "Path = %s" % staged["uefi"],
            "Type = FreeExec",
            "BaseImage = false",
            "Align = 2",
        ]
        if staged.get("uefi_dtb"):
            blocks += [
                "DeviceTreeBlob = Image-05",
            ]
        blocks += [""]
        if staged.get("uefi_dtb"):
            blocks += [
                "[Image-05]",
                "Name = uefi-dtb",
                "Path = %s" % staged["uefi_dtb"],
                "Type = DTB",
                "BaseImage = false",
                "Align = 3",
                "",
            ]
    blocks += ["[Manifest]", "Type = Manifest", ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(blocks))


def verify_dtb_entry(packed, entries, expected_index, staged_path, label):
    entry = entries[expected_index]
    if entry["type_name"] != "DTB":
        die("%s entry %d is not a DTB" % (label, expected_index))
    payload = packed[entry["offset"]:entry["offset"] + entry["size"]]
    expected = read(staged_path, label)
    if payload != expected:
        die("%s payload changed during packing" % label)


def verify(packed, stock, staged, args):
    m = manifest.parse(packed)
    if m["image_size"] != len(packed):
        die("manifest image_size %d != packed size %d" % (m["image_size"], len(packed)))
    base = m["base_image"]
    for field, off in (("instructions", 0x00), ("image_size", 0x10),
                       ("manifest_offset", 0x20), ("manifest_size", 0x28),
                       ("shim_offset", 0x30)):
        want = bootimg.u64(stock["kernel"], off)
        if base[field] != want:
            die("base image backup %s 0x%x != stock header 0x%x"
                % (field, base[field], want))
    if bootimg.u64(stock["kernel"], 0x20) or bootimg.u64(stock["kernel"], 0x28) \
            or bootimg.u64(stock["kernel"], 0x30):
        die("stock kernel header slots 0x20/0x28/0x30 are not zero; "
            "extract the kernel from a factory boot image")

    expected_names = ["Android", "Linux"]
    index = 2
    linux_dtb_index = None
    initrd_index = None
    uefi_index = None
    uefi_dtb_index = None
    if staged.get("dtb"):
        expected_names.append(os.path.splitext(os.path.basename(staged["dtb"]))[0] + "-dtb")
        linux_dtb_index = index
        index += 1
    if staged.get("initrd"):
        expected_names.append("initrd")
        initrd_index = index
        index += 1
    if staged.get("uefi"):
        expected_names.append("UEFI")
        uefi_index = index
        index += 1
    if staged.get("uefi_dtb"):
        expected_names.append("uefi-dtb")
        uefi_dtb_index = index
        index += 1
    expected_names.append("Attached Shim")

    names = [e["name"] for e in m["entries"]]
    if names != expected_names:
        die("manifest entries %r != expected %r" % (names, expected_names))
    if len(m["entries"]) != len(expected_names):
        die("manifest entry count mismatch")

    entries = m["entries"]
    android, linux = entries[:2]
    if android["type_name"] != "Linux" or "BASE_IMAGE" not in android["flag_names"]:
        die("entry 0 is not a Linux base image")
    if "EXECUTABLE" not in android["flag_names"]:
        die("entry 0 is not executable")
    if linux["type_name"] != "Linux":
        die("entry 1 is not a Linux image")

    if linux_dtb_index is not None:
        if "HAS_DTB" not in linux["flag_names"] or linux["dtb_entry"] != linux_dtb_index:
            die("Linux entry has an incorrect DTB reference")
        verify_dtb_entry(packed, entries, linux_dtb_index, staged["dtb"], "Linux DTB")
    elif "HAS_DTB" in linux["flag_names"]:
        die("Linux entry unexpectedly carries a DTB")

    if initrd_index is not None:
        initrd_entry = entries[initrd_index]
        if initrd_entry["type_name"] != "Blob" or \
                initrd_entry["size"] != os.path.getsize(staged["initrd"]):
            die("initrd entry mismatch")

    if uefi_index is not None:
        uefi = entries[uefi_index]
        if uefi["type_name"] != "FreeExec" or "EXECUTABLE" not in uefi["flag_names"]:
            die("UEFI entry is not an executable FreeExec payload")
        if uefi["entry_offset"] != 0 or uefi["flags"] & 1:
            die("UEFI entry must execute in place without BaseImage flag")
        uefi_payload = packed[uefi["offset"]:uefi["offset"] + uefi["size"]]
        if uefi_payload != read(staged["uefi"], "staged UEFI BootShim"):
            die("UEFI BootShim/FD bytes changed during packing")
        if uefi_dtb_index is not None:
            if "HAS_DTB" not in uefi["flag_names"] or uefi["dtb_entry"] != uefi_dtb_index:
                die("UEFI entry has an incorrect DTB reference")
            verify_dtb_entry(packed, entries, uefi_dtb_index,
                             staged["uefi_dtb"], "UEFI DTB")
        elif "HAS_DTB" in uefi["flag_names"]:
            die("UEFI entry unexpectedly carries a DTB")

    shim = entries[-1]
    if shim["type_name"] != "Shim" or "EXECUTABLE" not in shim["flag_names"]:
        die("last entry is not an executable Shim")
    if shim["offset"] != m["shim_offset"]:
        die("shim offset mismatch")
    if shim["size"] != os.path.getsize(args.runtime):
        die("shim size %d != runtime %d" % (shim["size"], os.path.getsize(args.runtime)))
    if m["timeout_ms"] != args.timeout_ms:
        die("timeout mismatch")
    expected_default = {"android": 0, "linux": 1, "uefi": uefi_index}[args.default]
    if expected_default is None or m["default_entry"] != expected_default:
        die("default entry %d != expected %s index %s" %
            (m["default_entry"], args.default, expected_default))
    for entry in entries:
        if entry["offset"] + entry["size"] > m["manifest_offset"]:
            die("entry %s overlaps manifest" % entry["name"])
    return m, {"linux_dtb_index": linux_dtb_index, "initrd_index": initrd_index,
               "uefi_index": uefi_index, "uefi_dtb_index": uefi_dtb_index}


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stock-boot", required=True, help="stock boot_a image/dump")
    ap.add_argument("--distro-boot", help="Linux Android boot image (Image.gz + DTB [+ initrd])")
    ap.add_argument("--linux-image", help="raw ARM64 Linux Image")
    ap.add_argument("--dtb", help="Linux DTB (required unless --no-dtb)")
    ap.add_argument("--no-dtb", action="store_true",
                    help="diagnostic: omit the Linux DTB and pass the ABL DT through")
    ap.add_argument("--initrd", help="optional Linux initramfs/initrd image")
    ap.add_argument("--uefi-boot", help="Android boot image containing BootShim.bin + UEFI.fd")
    ap.add_argument("--uefi-dtb", help="optional explicit UEFI DTB override; copied unchanged")
    ap.add_argument("--runtime", required=True, help="4 MiB kShimC runtime")
    ap.add_argument("--out", required=True, help="output boot image path")
    ap.add_argument("--default", choices=("android", "linux", "uefi"), default="android")
    ap.add_argument("--timeout-ms", type=int, default=8000)
    ap.add_argument("--bootargs", default="root=PARTLABEL=linux rw rootwait")
    ap.add_argument("--partition-size", type=int, default=DEFAULT_PARTITION)
    ap.add_argument("--packer", default=DEFAULT_PACKER)
    ap.add_argument("--work", default=os.path.join(ROOT, "out", "work"))
    ap.add_argument("--pad-to", type=int, help="pad the boot image to this size")
    ap.add_argument("--keep-work", action="store_true")
    args = ap.parse_args()

    for name in ("stock_boot", "distro_boot", "linux_image", "dtb", "initrd",
                 "uefi_boot", "uefi_dtb", "runtime", "packer", "out", "work"):
        value = getattr(args, name)
        if value:
            setattr(args, name, os.path.abspath(value))

    if args.distro_boot and (args.linux_image or args.dtb or args.initrd):
        die("--distro-boot cannot be combined with --linux-image/--dtb/--initrd")
    if args.uefi_dtb and not args.uefi_boot:
        die("--uefi-dtb requires --uefi-boot")
    if args.default == "uefi" and not args.uefi_boot:
        die("--default uefi requires --uefi-boot")

    temp_dirs = []
    if args.distro_boot:
        import extract
        tmp = tempfile.mkdtemp(prefix="kshim-distro-")
        temp_dirs.append(tmp)
        try:
            got = extract.extract(args.distro_boot, tmp, "linux")
        except Exception as e:
            die("cannot extract %s: %s" % (args.distro_boot, e))
        if "dtb" not in got:
            die("Linux boot image has no DTB; pass --linux-image/--dtb instead")
        args.linux_image = got["kernel"]["path"]
        args.dtb = got["dtb"]["path"]
        if "initrd" in got:
            args.initrd = got["initrd"]["path"]

    if not args.linux_image:
        die("--linux-image is required unless --distro-boot")
    if args.no_dtb and args.dtb:
        die("--dtb and --no-dtb are mutually exclusive")
    if not args.no_dtb and not args.dtb:
        die("--dtb is required unless --no-dtb")
    if args.initrd and args.no_dtb:
        die("--initrd requires a Linux DTB (kshim,initrd-entry lives there)")

    uefi_info = None
    if args.uefi_boot:
        import extract
        tmp = tempfile.mkdtemp(prefix="kshim-uefi-")
        temp_dirs.append(tmp)
        try:
            uefi_info = extract.extract_uefi_boot(args.uefi_boot, tmp, "uefi")
        except Exception as e:
            die("cannot extract UEFI BootShim from %s: %s" % (args.uefi_boot, e))
        args.uefi_payload = uefi_info["payload"]["path"]
        extracted_uefi_dtb = uefi_info.get("dtb", {}).get("path")
        if args.uefi_dtb and extracted_uefi_dtb:
            explicit = read(args.uefi_dtb, "explicit UEFI DTB")
            embedded = read(extracted_uefi_dtb, "extracted UEFI DTB")
            if explicit != embedded:
                die("--uefi-dtb differs from the DTB embedded in --uefi-boot")
        if not args.uefi_dtb:
            args.uefi_dtb = extracted_uefi_dtb

    args.default_section = {"android": "Image-00", "linux": "Image-01",
                            "uefi": "Image-04"}[args.default]
    if not os.path.exists(args.packer):
        die("packer not built: %s (run packer/build_packer.sh)" % args.packer)
    if args.timeout_ms <= 0:
        die("--timeout-ms must be positive")

    stock_data = read(args.stock_boot, "stock boot")
    try:
        stock = bootimg.parse(stock_data)
        bootimg.assert_raw_arm64_image(stock["kernel"], "stock kernel")
    except bootimg.BootImageError as e:
        die(str(e))
    if stock["version"] not in (1, 2, 3, 4):
        die("expected an Android boot v1/v2/v3/v4 stock image, got v%d" % stock["version"])

    linux_image = read(args.linux_image, "Linux Image")
    if linux_image[:2] == b"\x1f\x8b":
        try:
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            linux_image = d.decompress(linux_image) + d.flush()
        except zlib.error as e:
            die("cannot decompress Linux Image.gz: %s" % e)
        if not d.eof:
            die("truncated gzip stream in Linux Image.gz")
    try:
        bootimg.assert_raw_arm64_image(linux_image, "Linux Image")
    except bootimg.BootImageError as e:
        die(str(e))

    dtb = None
    if args.dtb:
        dtb = read(args.dtb, "Linux DTB")
        validate_dtb(dtb, args.dtb)
    uefi_dtb = None
    if args.uefi_dtb:
        uefi_dtb = read(args.uefi_dtb, "UEFI DTB")
        validate_dtb(uefi_dtb, args.uefi_dtb)

    runtime = read(args.runtime, "runtime")
    if len(runtime) != 4 * 1024 * 1024:
        die("runtime must be exactly 4 MiB, got %d" % len(runtime))
    initrd = read(args.initrd, "initrd") if args.initrd else None

    work = args.work
    os.makedirs(work, exist_ok=True)
    staged = {
        "android": os.path.join(work, "stock-kernel.img"),
        "linux": os.path.join(work, "linux-Image"),
        "packed": os.path.join(work, "packed-kernel.bin"),
    }
    for src, dst in ((stock["kernel"], staged["android"]), (linux_image, staged["linux"])):
        with open(dst, "wb") as f:
            f.write(src)
    if dtb:
        staged["dtb"] = os.path.join(work, os.path.basename(args.dtb))
    if initrd:
        staged["initrd"] = os.path.join(work, "initrd.img")
        with open(staged["initrd"], "wb") as f:
            f.write(initrd)
    if args.uefi_boot:
        staged["uefi"] = os.path.join(work, "uefi-bootshim-fd.bin")
        with open(staged["uefi"], "wb") as f:
            f.write(read(args.uefi_payload, "UEFI BootShim + FD"))
    if uefi_dtb:
        staged["uefi_dtb"] = os.path.join(work, "uefi.dtb")
        with open(staged["uefi_dtb"], "wb") as f:
            f.write(uefi_dtb)

    initrd_index = 3 if (initrd and dtb) else None
    if dtb:
        patch_dtb(args.dtb, staged["dtb"], args.bootargs, initrd_index)
    config = os.path.join(work, "pack.ini")
    write_config(config, args, staged)

    proc = subprocess.run([args.packer, config], capture_output=True, text=True)
    sys.stderr.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode != 0:
        die("MultiBootKernelPatcher failed (%d)" % proc.returncode)
    packed = read(staged["packed"], "packed kernel")
    m, entry_indices = verify(packed, stock, staged, args)

    out = bootimg.build(stock, packed, pad_to=None)
    total = len(out)
    limit = args.partition_size - AVB_RESERVE
    if total > limit:
        die("boot image %d B exceeds partition budget %d B (partition %d - AVB reserve %d)"
            % (total, limit, args.partition_size, AVB_RESERVE))
    pad = args.pad_to
    if pad is not None and pad < total:
        die("--pad-to %d smaller than image %d" % (pad, total))
    if pad is not None:
        out = bootimg.build(stock, packed, pad_to=pad)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "wb") as f:
        f.write(out)

    report = {
        "output": os.path.abspath(args.out),
        "size": len(out),
        "partition_size": args.partition_size,
        "free": args.partition_size - len(out),
        "header_version": stock["version"],
        "page_size": stock["page_size"],
        "packed_kernel_size": len(packed),
        "sha256": hashlib.sha256(out).hexdigest(),
        "default": args.default,
        "timeout_ms": args.timeout_ms,
        "linux_bootargs": args.bootargs if dtb else None,
        "initrd_index": entry_indices["initrd_index"],
        "uefi": ({k: uefi_info[k] for k in
                  ("compression", "bootshim_payload_offset", "uefi_base", "uefi_size",
                   "uefi_marker", "uefi_fd_sha256")} if uefi_info else None),
        "manifest": m,
    }
    with open(args.out + ".json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    if not args.keep_work:
        shutil.rmtree(work, ignore_errors=True)
    for tmp in temp_dirs:
        shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps({k: report[k] for k in
                      ("output", "size", "free", "header_version", "sha256", "default")},
                     indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
