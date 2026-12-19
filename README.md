# kShimC4elish

小米平板 5 Pro（`elish` / SM8250 Kona）的 kShimC 开机启动菜单，移植自 [kShimC4sheng](https://github.com/tc1911/kShimC4sheng)。

[English](README.en_US.md) | **简体中文**

刷入 `boot_a`（或先用 `fastboot boot` 临时启动测试）后，每次开机先进入横屏中文 Atlas 图形菜单（默认 **Android**、5 秒倒计时，音量键上下选择、电源键确认）：

- **Android**：完整保留原厂 `boot.img`（支持 v1–v4）的内核与 ramdisk，直接跳转原厂内核，无需切换槽位或二次重启。
- **Deepin**（Linux）：引导内嵌的 ARM64 `Image` + `DTB`（+ 可选 `initrd`），支持 Deepin / postmarketOS 等 Linux 发行版。
- **UEFI BootShim**（实验性）：可将符合 EDK2-MSM / Mu-Silicium 格式的 `BootShim.bin + UEFI.fd` 作为独立 `FreeExec` 菜单项启动；需使用 `--uefi-boot`，详情见 [UEFI BootShim 打包说明](docs/uefi-bootshim.zh-CN.md)。
- **UEFI-only 模式**：当 Linux 完全由 UEFI 启动时，可省略 `--distro-boot`，不把 Linux 内核、Linux DTB 和 initrd 打入 `boot_a`，只保留 Android、UEFI 和 kShim runtime。

## 当前实机状态

已在小米平板 5 Pro（CSOT 华星屏）实机验证通过：
- 横屏中文/英文 Atlas 菜单（`1600×2560` 逆时针旋转 270°）。
- 音量键 / 电源键控制、5 秒倒计时自动引导、上次启动项记忆、重启到 Recovery / Fastboot。
- 原厂 **Android** 与 **Deepin Linux** 双系统均正常引导启动。
- **触摸驱动默认已关闭**（`# CONFIG_KSHIM_TOUCH is not set`）。

### 实验性 NT36523 触摸研究记录（欢迎接力完善）

仓库中保留了实验性的 Novatek NT36523 SPI 触摸代码（`nvt_nt36523.c`、`nvt_csot_fw.h`、`dt/touch.c`），供有兴趣继续研究的开发者参考：
- 硬件 `QUPv3 SE4`（`0x00990000`）在 `kShimC` 启动阶段的 `GENI_FW_REVISION_RO == 0`（ABL 未加载 `qupv3fw`）。
- TLMM `NORTH`（`0x0F900000`）GPIO 模拟 SPI 测试中，`GPIO 8`（MOSI `0x0F908000`）、`GPIO 9`（MISO `0x0F909000`）、`GPIO 11`（CS `0x0F90B000`）均可正常读写翻转，但 `GPIO 10`（SCLK `0x0F90A000`）在 EL1 Non-Secure 下始终锁定为只读 `0x00c3`（`GPIO_OE=0` 上拉）。
- 后续可尝试方向：在 pre-boot 阶段向 QUPv3 SE4 加载 `qupv3fw`，或排查 `qcom_scm` / TZ 对 `GPIO 10` 的权限控制。如需测试，可在 `config/elish_defconfig` 中开启 `CONFIG_KSHIM_TOUCH=y` 与 `CONFIG_KSHIM_TOUCH_NVT_NT36523=y`。

## 本地编译与打包

### 1. 安装依赖并拉取子模块

Alpine Linux（含 WSL2 Alpine）：
```bash
bash scripts/setup_alpine.sh
bash scripts/fetch_deps.sh
```

Ubuntu 24.04：
```bash
bash scripts/setup_ubuntu24.sh
bash scripts/fetch_deps.sh
```

### 2. 编译 4 MiB runtime

```bash
rm -rf out/runtime
bash scripts/build_runtime.sh config/elish_defconfig out/runtime
```

### 3. 打包 `boot_a.img` 并测试

```bash
bash scripts/make-boot.sh \
  --stock-boot stock_boot_a.img \
  --distro-boot deepin-boot.img \
  --out out/boot_a.img

# 同时加入 UEFI BootShim 菜单项（保留 kShim Linux 启动项）
bash scripts/make-boot.sh \
  --stock-boot stock_boot_a.img \
  --distro-boot deepin-boot.img \
  --uefi-boot Mu-elish.img \
  --uefi-dtb elish-csot.dtb \
  --default android \
  --out out/boot_a-uefi.img

# UEFI-only：不再将 Linux Image、Linux DTB 或 initrd 打入 boot_a
bash scripts/make-boot.sh \
  --stock-boot stock_boot_a.img \
  --uefi-boot Mu-elish.img \
  --uefi-dtb elish-csot.dtb \
  --default uefi \
  --out out/boot_a-uefi-only.img

# 建议先使用 fastboot boot 临时启动验证，确认正常后再刷入分区
fastboot boot out/boot_a.img
```

> 刷机前请务必在本地备份原厂 `boot_a` / `boot_b`，切勿将个人固件镜像提交到 Git 仓库。
