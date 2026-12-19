#!/usr/bin/env bash
# One-shot: stock Android boot + optional Linux and/or UEFI payloads -> boot_a.img
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$ROOT/config/elish.env"

usage() {
  cat <<'USAGE'
usage:
  scripts/make-boot.sh --stock-boot <stock_boot_a.img> [Linux payload] --uefi-boot <uefi-boot.img> [options]
  scripts/make-boot.sh --stock-boot <stock_boot_a.img> --distro-boot <linux-boot.img> [options]
  scripts/make-boot.sh --stock-boot <stock_boot_a.img> --linux-image <Image> --dtb <dtb> [--initrd <img>] [options]

Linux payload is optional when --uefi-boot is supplied. In that mode, no Linux
kernel, Linux DTB or initrd is added to boot_a; Linux must be started by UEFI.

UEFI entry:
  --uefi-boot <boot.img>    EDK2-MSM / Mu-Silicium BootShim + UEFI FD Android boot image
  --uefi-dtb <dtb>          explicit UEFI DTB (only if boot image has no DTB)

options:
  --out <file>        output image (default: out/boot_a.img)
  --runtime <file>    kShimC runtime (default: out/runtime.bin, 4 MiB)
  --default android|linux|uefi menu default (default: android)
  --timeout-ms N      menu timeout (default: 8000)
  --bootargs STR      Linux cmdline (default: root=PARTLABEL=linux rw rootwait)
  --keep-payload      keep the extracted payload directory
  -h, --help

The runtime contains the menu and handoff code. Rebuild it after changing any
vendor/kshim/src source or config; this script never silently rebuilds it.
Extract + repack alone do not need a cross compiler. If the packer binary is
missing it is built with cmake.
USAGE
}

stock=""; distro=""; image=""; dtb=""; initrd=""; uefi=""; uefi_dtb=""
out="$ROOT/out/boot_a.img"; runtime="${KSHIM_RUNTIME:-}"
if [ -z "$runtime" ]; then
  if [ -f "$ROOT/out/runtime.bin" ]; then runtime="$ROOT/out/runtime.bin"
  else runtime="$ROOT/out/runtime.bin"; fi
fi
default="$ELISH_DEFAULT_OS"; timeout="$ELISH_TIMEOUT_MS"; bootargs="$ELISH_BOOTARGS"
keep=0
while [ $# -gt 0 ]; do
  case "$1" in
    --stock-boot) stock=$2; shift 2 ;;
    --distro-boot) distro=$2; shift 2 ;;
    --linux-image) image=$2; shift 2 ;;
    --dtb) dtb=$2; shift 2 ;;
    --initrd) initrd=$2; shift 2 ;;
    --uefi-boot) uefi=$2; shift 2 ;;
    --uefi-dtb) uefi_dtb=$2; shift 2 ;;
    --out|-o) out=$2; shift 2 ;;
    --runtime) runtime=$2; shift 2 ;;
    --default) default=$2; shift 2 ;;
    --timeout-ms) timeout=$2; shift 2 ;;
    --bootargs) bootargs=$2; shift 2 ;;
    --keep-payload) keep=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
done

[ -n "$stock" ] || { echo "missing --stock-boot" >&2; usage >&2; exit 1; }
[ -f "$stock" ] || { echo "missing file: $stock" >&2; exit 1; }
[ -z "$uefi_dtb" ] || [ -n "$uefi" ] || { echo "--uefi-dtb requires --uefi-boot" >&2; exit 1; }
[ -z "$uefi" ] || [ -f "$uefi" ] || { echo "missing UEFI boot image: $uefi" >&2; exit 1; }
[ -z "$uefi_dtb" ] || [ -f "$uefi_dtb" ] || { echo "missing UEFI DTB: $uefi_dtb" >&2; exit 1; }
if [ -n "$distro" ]; then
  [ -z "$image$dtb$initrd" ] || { echo "use either --distro-boot or --linux-image/--dtb" >&2; exit 1; }
elif [ -n "$image$dtb$initrd" ]; then
  [ -n "$image" ] && [ -n "$dtb" ] || { echo "raw Linux payload requires both --linux-image and --dtb" >&2; exit 1; }
elif [ -z "$uefi" ]; then
  echo "Linux payload is optional only when --uefi-boot is supplied" >&2
  usage >&2; exit 1
fi

if [ ! -x "$ROOT/build/packer/MultiBootKernelPatcher" ]; then
  echo "== building MultiBootKernelPatcher"
  cmake -S "$ROOT/vendor/packer" -B "$ROOT/build/packer" \
        -DBUILD_SHIMS=OFF -DCMAKE_BUILD_TYPE=Release >/dev/null
  cmake --build "$ROOT/build/packer" -j"${JOBS:-8}" >/dev/null
fi

if [ ! -f "$runtime" ]; then
  echo "missing runtime: $runtime" >&2
  echo "build it once: scripts/build_runtime.sh config/elish_defconfig out/runtime" >&2
  echo "(or copy an existing 4 MiB kShimC.bin and pass --runtime)" >&2
  exit 1
fi
rsize=$(stat -c %s "$runtime")
[ "$rsize" -eq 4194304 ] || { echo "runtime must be exactly 4 MiB, got $rsize" >&2; exit 1; }
if find "$ROOT/vendor/kshim/src" "$ROOT/config/elish_defconfig" -type f -newer "$runtime" -print -quit | grep -q .; then
  echo "error: runtime is older than kShim runtime sources/configuration" >&2
  echo "rebuild it with: scripts/build_runtime.sh config/elish_defconfig out/runtime" >&2
  echo "then pass --runtime out/runtime.bin when packaging" >&2
  exit 1
fi

mkdir -p "$ROOT/out"
work=$(mktemp -d "$ROOT/out/.make-boot.XXXXXX")
cleanup() { [ "$keep" -eq 1 ] || rm -rf "$work"; }
trap cleanup EXIT

prep=(--stock-boot "$stock" --out "$work")
if [ -n "$distro" ]; then
  prep+=(--distro-boot "$distro")
elif [ -n "$image" ]; then
  prep+=(--linux-image "$image" --dtb "$dtb")
  [ -n "$initrd" ] && prep+=(--initrd "$initrd")
fi
"$ROOT/scripts/prepare.sh" "${prep[@]}"
[ "$keep" -eq 1 ] && echo "payload kept in $work"

build_args=(--payload "$work" --runtime "$runtime" --out "$out"
            --default "$default" --timeout-ms "$timeout" --bootargs "$bootargs")
[ -n "$uefi" ] && build_args+=(--uefi-boot "$uefi")
[ -n "$uefi_dtb" ] && build_args+=(--uefi-dtb "$uefi_dtb")
"$ROOT/scripts/build.sh" "${build_args[@]}"

echo
echo "boot image: $out"
echo "next: fastboot flash boot_a $out   (or scripts/flash.sh --image $out)"
