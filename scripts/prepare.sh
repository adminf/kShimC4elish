#!/usr/bin/env bash
# Extract the stock Android kernel and an optional Linux payload.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$ROOT/config/elish.env"

usage() {
  cat <<'USAGE'
usage: scripts/prepare.sh --stock-boot <boot_a.img> [Linux payload options] --out <dir>

Linux payload options (optional):
  --distro-boot <linux-boot.img>
  --linux-image <Image> --dtb <dtb> [--initrd <img>]

--stock-boot   full boot_a dump or stock boot image
--distro-boot  community Linux boot image (Image.gz + DTB [+ initrd])
--linux-image  raw ARM64 Image (alternative to --distro-boot)
--dtb          device tree blob (alternative to --distro-boot)
--initrd       optional initrd (alternative to --distro-boot)
USAGE
}

stock=""; distro=""; image=""; dtb=""; initrd=""; out=""
while [ $# -gt 0 ]; do
  case "$1" in
    --stock-boot) stock=$2; shift 2 ;;
    --distro-boot) distro=$2; shift 2 ;;
    --linux-image) image=$2; shift 2 ;;
    --dtb) dtb=$2; shift 2 ;;
    --initrd) initrd=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
done

[ -n "$stock" ] && [ -n "$out" ] || { usage >&2; exit 1; }
if [ -n "$distro" ]; then
  [ -z "$image$dtb$initrd" ] || { echo "use either --distro-boot or raw Linux inputs" >&2; exit 1; }
elif [ -n "$image$dtb$initrd" ]; then
  [ -n "$image" ] && [ -n "$dtb" ] || { echo "raw Linux input requires both --linux-image and --dtb" >&2; exit 1; }
fi
mkdir -p "$out"

python3 "$ROOT/packer/extract.py" --stock --boot "$stock" --out "$out" --prefix "$ELISH_STOCK_PREFIX"

if [ -n "$distro" ]; then
  python3 "$ROOT/packer/extract.py" --boot "$distro" --out "$out" --prefix "$ELISH_LINUX_PREFIX"
elif [ -n "$image" ]; then
  cp "$image" "$out/$ELISH_LINUX_PREFIX-Image"
  cp "$dtb" "$out/$ELISH_LINUX_PREFIX.dtb"
  if [ -n "$initrd" ]; then cp "$initrd" "$out/$ELISH_LINUX_PREFIX-initrd.img"; fi
fi

echo
echo "payload ready in $out:"
ls -l "$out"
