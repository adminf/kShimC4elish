#!/usr/bin/env bash
# Build out/boot_a.img from an extracted payload directory.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$ROOT/config/elish.env"

usage() {
  cat <<'USAGE'
usage: scripts/build.sh --payload <dir> --runtime <kShimC.bin> --out <boot_a.img> [options]

payload dir must contain:
  stock-boot.img       stock Android boot image (v4)
  linux-Image          Linux kernel (raw ARM64 Image)
  linux.dtb            device tree blob
  linux-initrd.img     optional initrd

options:
  --default android|linux|uefi menu default (default: android)
  --uefi-boot <boot.img>    optional EDK2-MSM / Mu-Silicium BootShim + UEFI FD image
  --uefi-dtb <dtb>          optional UEFI DTB override (requires --uefi-boot)
  --timeout-ms N            menu timeout (default: 8000)
  --bootargs STR            Linux cmdline (default: config/sheng.env)
  --partition-size N        boot partition size (default: 201326592)
  --keep-work               keep out/work
USAGE
}

payload=""; runtime=""; out=""; uefi=""; uefi_dtb=""
default="$ELISH_DEFAULT_OS"; timeout="$ELISH_TIMEOUT_MS"
bootargs="$ELISH_BOOTARGS"; part="$ELISH_BOOT_PARTITION_SIZE"; keep=()
while [ $# -gt 0 ]; do
  case "$1" in
    --payload) payload=$2; shift 2 ;;
    --runtime) runtime=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    --uefi-boot) uefi=$2; shift 2 ;;
    --uefi-dtb) uefi_dtb=$2; shift 2 ;;
    --default) default=$2; shift 2 ;;
    --timeout-ms) timeout=$2; shift 2 ;;
    --bootargs) bootargs=$2; shift 2 ;;
    --partition-size) part=$2; shift 2 ;;
    --keep-work) keep=(--keep-work); shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
done
[ -n "$payload" ] && [ -n "$runtime" ] && [ -n "$out" ] || { usage >&2; exit 1; }

for f in "$payload/stock-boot.img" "$payload/linux-Image" "$payload/linux.dtb" "$runtime"; do
  [ -f "$f" ] || { echo "missing: $f" >&2; exit 1; }
done
if [ -n "$uefi_dtb" ] && [ -z "$uefi" ]; then
  echo "--uefi-dtb requires --uefi-boot" >&2; exit 1
fi
if [ -n "$uefi" ]; then
  [ -f "$uefi" ] || { echo "missing UEFI boot image: $uefi" >&2; exit 1; }
fi
if [ -n "$uefi_dtb" ]; then
  [ -f "$uefi_dtb" ] || { echo "missing UEFI DTB: $uefi_dtb" >&2; exit 1; }
fi
initrd=()
if [ -f "$payload/linux-initrd.img" ]; then initrd=(--initrd "$payload/linux-initrd.img"); fi
uefi_args=()
if [ -n "$uefi" ]; then uefi_args+=(--uefi-boot "$uefi"); fi
if [ -n "$uefi_dtb" ]; then uefi_args+=(--uefi-dtb "$uefi_dtb"); fi

python3 "$ROOT/packer/make_boot.py" \
  --stock-boot "$payload/stock-boot.img" \
  --linux-image "$payload/linux-Image" \
  --dtb "$payload/linux.dtb" \
  "${initrd[@]}" \
  "${uefi_args[@]}" \
  --runtime "$runtime" \
  --out "$out" \
  --default "$default" \
  --timeout-ms "$timeout" \
  --bootargs "$bootargs" \
  --partition-size "$part" \
  "${keep[@]}"
