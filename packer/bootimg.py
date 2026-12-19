#!/usr/bin/env python3
"""Android boot image v0-v4 parser/writer (stdlib only)."""

import struct

MAGIC = b"ANDROID!"
ARM64_MAGIC = b"ARM\x64"
GZIP_MAGIC = b"\x1f\x8b"
QC_ABOOT_MAGIC = b"UNCOMPRESSED_IMG"
LZ4_MAGIC = b"\x02\x21\x4c\x18"


class BootImageError(Exception):
    pass


def u32(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


def u64(buf, off):
    return struct.unpack_from("<Q", buf, off)[0]


def put32(buf, off, value):
    struct.pack_into("<I", buf, off, value)


def put64(buf, off, value):
    struct.pack_into("<Q", buf, off, value)


def align_up(value, alignment):
    return (value + alignment - 1) // alignment * alignment


def _cstr(buf):
    return bytes(buf).split(b"\x00", 1)[0]


def _slice(data, offset, size, label):
    if size == 0:
        return b""
    if offset < 0 or size < 0 or offset > len(data) or size > len(data) - offset:
        raise BootImageError("%s extends past image (offset 0x%x, size 0x%x, image 0x%x)" %
                             (label, offset, size, len(data)))
    return bytes(data[offset:offset + size])


def assert_raw_arm64_image(kernel, label="kernel"):
    """Reject gzip/QC-ABOOT payloads: Linux mode needs a raw ARM64 Image."""
    if len(kernel) < 0x40:
        raise BootImageError("%s too small: %d" % (label, len(kernel)))
    if kernel[:2] == GZIP_MAGIC:
        raise BootImageError("%s is gzip-compressed; decompress to a raw Image" % label)
    if kernel[:4] == LZ4_MAGIC:
        raise BootImageError("%s is lz4-compressed; decompress with `lz4 -d`" % label)
    if kernel[:len(QC_ABOOT_MAGIC)] == QC_ABOOT_MAGIC:
        raise BootImageError("%s is a QC ABOOT image, not an ARM64 Image" % label)
    if kernel[0x38:0x3C] != ARM64_MAGIC:
        raise BootImageError(
            "%s has no ARM64 magic at 0x38 (got %r)" % (label, kernel[0x38:0x3C]))


def parse(data):
    """Parse Android boot images v0-v4, including v1/v2 trailing components."""
    if len(data) < 44:
        raise BootImageError("boot image truncated: %d" % len(data))
    if data[:8] != MAGIC:
        raise BootImageError("bad boot magic: %r" % data[:8])

    version = u32(data, 40)
    info = {"version": version, "raw": bytes(data), "size": len(data)}

    if version in (0, 1, 2):
        if len(data) < 1632:
            raise BootImageError("legacy boot header truncated: %d" % len(data))
        page = u32(data, 36)
        if page <= 0 or page > 65536 or page & (page - 1):
            raise BootImageError("bad page size: %d" % page)
        kernel_size = u32(data, 8)
        ramdisk_size = u32(data, 16)
        second_size = u32(data, 24)
        header_size = u32(data, 1644) if version >= 1 else 1632
        if version >= 1 and header_size == 0:
            header_size = 1632
        if page < header_size:
            raise BootImageError("page size %d smaller than header %d" % (page, header_size))

        kernel_off = page
        kernel = _slice(data, kernel_off, kernel_size, "kernel")
        ramdisk_off = align_up(kernel_off + kernel_size, page) if ramdisk_size else 0
        ramdisk = _slice(data, ramdisk_off, ramdisk_size, "ramdisk")
        second_preceding_end = (ramdisk_off + ramdisk_size
                                if ramdisk_size else kernel_off + kernel_size)
        second_off = (align_up(second_preceding_end, page)
                      if second_size else 0)
        second = _slice(data, second_off, second_size, "second stage")

        recovery_dtbo_size = u32(data, 1632) if version >= 1 else 0
        recovery_dtbo_offset = u64(data, 1636) if version >= 1 else 0
        if recovery_dtbo_size:
            # Header v1+ stores an absolute offset. Validate that it does not
            # overlap the preceding components, but retain the encoded offset.
            minimum = align_up((second_off + second_size) if second_size else
                               (ramdisk_off + ramdisk_size if ramdisk_size else
                                kernel_off + kernel_size), page)
            if recovery_dtbo_offset < minimum:
                raise BootImageError("recovery_dtbo_offset overlaps earlier boot components")
            recovery_dtbo = _slice(data, recovery_dtbo_offset,
                                   recovery_dtbo_size, "recovery_dtbo")
        else:
            recovery_dtbo_offset = 0
            recovery_dtbo = b""

        dtb_size = u32(data, 1648) if version >= 2 else 0
        dtb_addr = u64(data, 1652) if version >= 2 else 0
        if dtb_size:
            dtb_minimum = (align_up(recovery_dtbo_offset + recovery_dtbo_size, page)
                           if recovery_dtbo_size else
                           align_up((second_off + second_size) if second_size else
                                    (ramdisk_off + ramdisk_size if ramdisk_size else
                                     kernel_off + kernel_size), page))
            dtb_off = dtb_minimum
            dtb = _slice(data, dtb_off, dtb_size, "DTB")
        else:
            dtb_off = 0
            dtb = b""

        info.update({
            "page_size": page,
            "header_size": header_size,
            "kernel_size": kernel_size,
            "kernel_offset": kernel_off,
            "kernel": kernel,
            "ramdisk_size": ramdisk_size,
            "ramdisk_offset": ramdisk_off,
            "ramdisk": ramdisk,
            "second_size": second_size,
            "second_offset": second_off,
            "second": second,
            "recovery_dtbo_size": recovery_dtbo_size,
            "recovery_dtbo_offset": recovery_dtbo_offset,
            "recovery_dtbo": recovery_dtbo,
            "dtb_size": dtb_size,
            "dtb_offset": dtb_off,
            "dtb": dtb,
            "dtb_addr": dtb_addr,
            "os_version": u32(data, 44),
            "cmdline": _cstr(data[64:576]) + _cstr(data[608:1632]),
            "name": _cstr(data[48:64]),
        })
        return info

    if version in (3, 4):
        page = 4096
        kernel_size = u32(data, 8)
        header_size = u32(data, 20)
        expected = 1584 if version == 4 else 1580
        if header_size != expected:
            raise BootImageError(
                "header_size %d != %d for v%d" % (header_size, expected, version))
        if len(data) < page:
            raise BootImageError("boot v%d header page truncated" % version)
        kernel_off = page
        kernel = _slice(data, kernel_off, kernel_size, "kernel")
        ramdisk_size = u32(data, 12)
        ramdisk_off = align_up(kernel_off + kernel_size, page) if ramdisk_size else 0
        ramdisk = _slice(data, ramdisk_off, ramdisk_size, "ramdisk")
        info.update({
            "page_size": page,
            "header_size": header_size,
            "kernel_size": kernel_size,
            "kernel_offset": kernel_off,
            "kernel": kernel,
            "ramdisk_size": ramdisk_size,
            "ramdisk_offset": ramdisk_off,
            "ramdisk": ramdisk,
            "second_size": 0,
            "second_offset": 0,
            "second": b"",
            "recovery_dtbo_size": 0,
            "recovery_dtbo_offset": 0,
            "recovery_dtbo": b"",
            "dtb_size": 0,
            "dtb_offset": 0,
            "dtb": b"",
            "dtb_addr": 0,
            "os_version": u32(data, 16),
            "cmdline": _cstr(data[44:1580]),
            "name": b"",
            "signature_size": u32(data, 1580) if version == 4 else 0,
        })
        return info

    raise BootImageError("unsupported header version %d" % version)


def build(orig, kernel, pad_to=None):
    """Write a boot image retaining the original header and legacy components."""
    version = orig["version"]
    page = orig["page_size"]
    header = bytearray(orig["raw"][:page])

    ramdisk = b""
    second = b""
    recovery_dtbo = b""
    dtb = b""
    if version in (0, 1, 2):
        ramdisk = orig.get("ramdisk", b"")
        second = orig.get("second", b"")
        recovery_dtbo = orig.get("recovery_dtbo", b"")
        dtb = orig.get("dtb", b"")
        put32(header, 8, len(kernel))
        put32(header, 16, len(ramdisk))
        put32(header, 24, len(second))
        if version >= 1:
            put32(header, 1632, len(recovery_dtbo))
        if version >= 2:
            put32(header, 1648, len(dtb))
    elif version in (3, 4):
        put32(header, 8, len(kernel))
        put32(header, 12, 0)          # v3/v4 ramdisk is deliberately omitted, as before
        put32(header, 20, 1584 if version == 4 else 1580)
        if version == 4:
            put32(header, 1580, 0)    # signature_size
    else:
        raise BootImageError("unsupported header version %d" % version)

    out = bytearray(header)
    for part in (kernel, ramdisk, second):
        if part:
            out += part
            out += b"\x00" * (align_up(len(out), page) - len(out))

    if version >= 1 and version <= 2:
        if recovery_dtbo:
            put64(header, 1636, len(out))
            out[0:page] = header
            out += recovery_dtbo
            out += b"\x00" * (align_up(len(out), page) - len(out))
        else:
            put64(header, 1636, 0)
            out[0:page] = header
        if version >= 2 and dtb:
            out += dtb
            out += b"\x00" * (align_up(len(out), page) - len(out))
    if pad_to is not None:
        if len(out) > pad_to:
            raise BootImageError(
                "image %d bytes exceeds pad target %d" % (len(out), pad_to))
        out += b"\x00" * (pad_to - len(out))

    return bytes(out)
