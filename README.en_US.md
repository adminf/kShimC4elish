# kShimC4elish

A pre-boot dual-OS menu for the **Xiaomi Pad 5 Pro** (`elish` / SM8250 Kona),
ported from [kShimC4sheng](https://github.com/tc1911/kShimC4sheng).

**English** | [简体中文](README.zh-CN.md)

After flashing to `boot_a` (or testing via `fastboot boot`), every boot starts
with a landscape Atlas UI menu (5-second countdown, default **Android**; use
volume keys to move and power key to confirm):

- **Android** — jumps to the stock kernel + ramdisk (`boot.img` v1–v4 supported).
  No slot switch, no reboot.
- **Deepin** (Linux) — boots an embedded ARM64 `Image` + `DTB` (and optional
  `initrd`), e.g. Deepin / postmarketOS / UEFI payload.

## Status

Verified on real hardware (Xiaomi Pad 5 Pro CSOT):
- Landscape Chinese/English Atlas UI (`1600x2560`, 270° CCW rotation).
- Volume / Power keys, 5s countdown, last-boot record, Recovery / Fastboot reboot.
- Both stock **Android** (Header v3) and **Deepin Linux** (Header v0) boot cleanly.
- Touch is **disabled by default** (`# CONFIG_KSHIM_TOUCH is not set`).

### Experimental NT36523 Touch Notes (WIP / Help Wanted)

Experimental Novatek NT36523 SPI touch code (`nvt_nt36523.c`, `nvt_csot_fw.h`,
`dt/touch.c`) is kept in the repository for anyone interested in continuing
touch support:
- Hardware `QUPv3 SE4` (`0x00990000`) has `GENI_FW_REVISION_RO == 0` at `kShimC`
  boot time (ABL does not load `qupv3fw`).
- GPIO bit-bang SPI on TLMM `NORTH` (`0x0F900000`): `GPIO 8` (MOSI, `0x0F908000`),
  `GPIO 9` (MISO, `0x0F909000`), and `GPIO 11` (CS, `0x0F90B000`) toggle cleanly,
  while `GPIO 10` (SCLK, `0x0F90A000`) remains read-only at `0x00c3` (`GPIO_OE=0`,
  pull-up) in EL1 Non-Secure.
- Possible directions: loading `qupv3fw` into QUPv3 SE4 or investigating `qcom_scm`
  / TZ permissions on `GPIO 10`. Enable `CONFIG_KSHIM_TOUCH=y` and
  `CONFIG_KSHIM_TOUCH_NVT_NT36523=y` in `config/elish_defconfig` to test.

## Quick start

### 1. Install dependencies & fetch sources

On Alpine Linux (including WSL2 Alpine):
```sh
bash scripts/setup_alpine.sh
bash scripts/fetch_deps.sh
```

On Ubuntu 24.04:
```sh
bash scripts/setup_ubuntu24.sh
bash scripts/fetch_deps.sh
```

### 2. Build the 4 MiB runtime

```sh
rm -rf out/runtime
bash scripts/build_runtime.sh config/elish_defconfig out/runtime
```

### 3. Pack `boot_a.img` & test

```sh
bash scripts/make-boot.sh \
  --stock-boot stock_boot_a.img \
  --distro-boot deepin-boot.img \
  --out out/boot_a.img

# UEFI-only: no Linux kernel / DTB / initrd is embedded
bash scripts/make-boot.sh \
  --stock-boot stock_boot_a.img \
  --uefi-boot mu-silicium-uefi-boot.img \
  --uefi-dtb elish-uefi.dtb \
  --default android \
  --out out/boot_a-uefi-only.img

# Test one-shot boot first without flashing:
fastboot boot out/boot_a.img
```

> Keep backups of your stock `boot_a` / `boot_b` locally; do not commit them.
