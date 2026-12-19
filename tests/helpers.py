import gzip
import os
import struct
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys_path = os.path.join(ROOT, "packer")


def make_image(size=8192, text_offset=0):
    k = bytearray(size)
    struct.pack_into("<I", k, 0, 0x14000040)   # b +0x100
    struct.pack_into("<I", k, 4, 0xD503201F)   # nop
    struct.pack_into("<Q", k, 8, text_offset)
    struct.pack_into("<Q", k, 16, size)
    struct.pack_into("<Q", k, 24, 0)
    struct.pack_into("<Q", k, 32, 0)
    struct.pack_into("<Q", k, 40, 0)
    struct.pack_into("<Q", k, 48, 0)
    struct.pack_into("<I", k, 56, 0x644D5241)
    return bytes(k)


def make_v4_boot(kernel, cmdline=b"androidboot.hardware=qcom"):
    h = bytearray(4096)
    h[0:8] = b"ANDROID!"
    struct.pack_into("<I", h, 8, len(kernel))
    struct.pack_into("<I", h, 12, 0)
    struct.pack_into("<I", h, 16, 0)
    struct.pack_into("<I", h, 20, 1584)
    struct.pack_into("<I", h, 40, 4)
    h[44:44 + len(cmdline)] = cmdline
    struct.pack_into("<I", h, 1580, 0)
    return bytes(h) + kernel


def make_v0_boot(kernel, ramdisk=b"", page=4096):
    h = bytearray(page)
    h[0:8] = b"ANDROID!"
    struct.pack_into("<I", h, 8, len(kernel))
    struct.pack_into("<I", h, 16, len(ramdisk))
    struct.pack_into("<I", h, 36, page)
    struct.pack_into("<I", h, 40, 0)
    struct.pack_into("<I", h, 44, 0)
    out = bytes(h) + kernel
    out += b"\0" * ((-len(out)) % page)
    out += ramdisk
    return out


def make_dtb(path, compatible="xiaomi,sheng", extra=""):
    # Build a valid FDT with the repository's pure-Python implementation so
    # extraction/packing regression tests do not depend on an external dtc.
    if extra:
        # Preserve the historical escape hatch for callers supplying DTS
        # fragments; no current test needs it, but keep its semantics intact.
        dts = path + ".dts"
        with open(dts, "w") as f:
            f.write("/dts-v1/;\n/ {\n compatible = \"%s\", \"qcom,sm8550\";\n"
                    " #address-cells = <2>;\n #size-cells = <2>;\n%s};\n"
                    % (compatible, extra))
        subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", path, dts],
                       check=True, capture_output=True)
        return path

    sys.path.insert(0, sys_path)
    import fdt
    root = fdt.Node("")
    tree = fdt.Fdt(root, b"")
    tree.set("/", "compatible", (compatible + "\0qcom,sm8550\0").encode())
    tree.set("/", "#address-cells", struct.pack(">I", 2))
    tree.set("/", "#size-cells", struct.pack(">I", 2))
    tree.write(path, slack=0)
    return path


def gzip_bytes(data):
    return gzip.compress(data)


def make_v2_boot(kernel, dtb, ramdisk=b"", second=b"", recovery_dtbo=b"", page=4096):
    """Build a boot v2 image with the real page-aligned component ordering."""
    h = bytearray(page)
    h[0:8] = b"ANDROID!"
    struct.pack_into("<I", h, 8, len(kernel))
    struct.pack_into("<I", h, 16, len(ramdisk))
    struct.pack_into("<I", h, 24, len(second))
    struct.pack_into("<I", h, 36, page)
    struct.pack_into("<I", h, 40, 2)
    struct.pack_into("<I", h, 1644, 1660)
    struct.pack_into("<I", h, 1648, len(dtb))
    struct.pack_into("<Q", h, 1652, 0x9fc00000)

    out = bytearray(h)
    for part in (kernel, ramdisk, second):
        if part:
            out.extend(part)
            out.extend(b"\0" * ((-len(out)) % page))
    if recovery_dtbo:
        struct.pack_into("<I", out, 1632, len(recovery_dtbo))
        struct.pack_into("<Q", out, 1636, len(out))
        out.extend(recovery_dtbo)
        out.extend(b"\0" * ((-len(out)) % page))
    else:
        struct.pack_into("<I", out, 1632, 0)
        struct.pack_into("<Q", out, 1636, 0)
    out.extend(dtb)
    out.extend(b"\0" * ((-len(out)) % page))
    return bytes(out)


def make_uefi_bootshim(fd_size=0x1000, firmware_base=0x9fc00000,
                       payload_offset=0x90):
    """Create a minimal EDK2-MSM BootShim header and synthetic FD for tests."""
    if fd_size <= 0 or fd_size & 0xf:
        raise ValueError("fd_size must be a positive multiple of 16")
    payload = bytearray(payload_offset + fd_size)
    imm = payload_offset & ((1 << 21) - 1)
    adr_x1 = 0x10000001 | ((imm & 0x3) << 29) | (((imm >> 2) & 0x7ffff) << 5)
    struct.pack_into("<I", payload, 0, adr_x1)
    branch_to_start = (0x58 - 4) // 4
    struct.pack_into("<I", payload, 4, 0x14000000 | branch_to_start)
    payload[0x38:0x3c] = b"ARM\x64"
    payload[0x40:0x48] = b"EDK2-MSM"
    struct.pack_into("<Q", payload, 0x48, firmware_base)
    struct.pack_into("<Q", payload, 0x50, fd_size)
    for i in range(payload_offset, len(payload)):
        payload[i] = (i * 37 + 11) & 0xff
    return bytes(payload)



def make_mu_silicium_bootshim(fd_size=0x1000, firmware_base=0x9fc00000,
                               payload_offset=0x70):
    """Create a synthetic Mu-Silicium BootShim with REQUIRES_KERNEL_HEADER=1."""
    if fd_size <= 0 or fd_size & 0xf:
        raise ValueError("fd_size must be a positive multiple of 16")
    if payload_offset < 0x50 or payload_offset & 0xf:
        raise ValueError("payload_offset must be 16-byte aligned and after the shim")
    payload = bytearray(payload_offset + fd_size)
    imm = payload_offset & ((1 << 21) - 1)
    adr_x1 = 0x10000001 | ((imm & 0x3) << 29) | (((imm >> 2) & 0x7ffff) << 5)
    struct.pack_into("<I", payload, 0, adr_x1)
    branch_to_start = (0x40 - 4) // 4
    struct.pack_into("<I", payload, 4, 0x14000000 | branch_to_start)
    struct.pack_into("<Q", payload, 0x08, firmware_base)  # FD_BASE
    struct.pack_into("<Q", payload, 0x10, fd_size)        # FD_SIZE
    payload[0x38:0x3c] = b"ARM\x64"
    struct.pack_into("<I", payload, 0x40, 0xaa0103e4)      # mov x4, x1
    for i in range(payload_offset, len(payload)):
        payload[i] = (i * 29 + 7) & 0xff
    return bytes(payload)
