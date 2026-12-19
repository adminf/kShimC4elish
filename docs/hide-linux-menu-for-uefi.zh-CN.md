# 通过 UEFI 启动 Linux 时隐藏 kShim 的 Linux 菜单项

本配置适用于希望主菜单只显示 Android 和 UEFI、再从 Mu-Silicium/EDK2 的 UEFI Boot Manager 启动 Linux 的情况。

## 配置

`config/elish_defconfig` 已启用：

```text
CONFIG_KSHIM_MENU_HIDE_LINUX=y
```

该选项只隐藏 manifest 中 `Type=Linux` 且不是 `BaseImage` 的可执行项目。它不会隐藏 Android 基础镜像，也不会影响 `Type=FreeExec` 的 UEFI 项。

如果希望进一步从 `boot_a` 中彻底移除 Linux 内核、Linux DTB 和 initrd，可以不传 `--distro-boot`、`--linux-image`、`--dtb` 或 `--initrd`，只传 `--uefi-boot`。打包器会生成 Android + UEFI + UEFI DTB + Attached Shim 的 manifest；不会创建空的 Linux 占位条目。

UEFI-only 模式要求提供 `--uefi-boot`，以避免误操作时意外生成没有 Linux/UEFI 启动入口的镜像。此时 `--default linux` 会被拒绝，默认项应选择 `android` 或 `uefi`。

## 重新编译

修改 defconfig 后必须重新编译 4 MiB runtime，再通过 `--runtime` 显式打包：

```bash
rm -rf out/runtime
bash scripts/build_runtime.sh config/elish_defconfig out/runtime
sha256sum out/runtime.bin
```

然后选择以下一种打包方式重新生成 `boot_a`。

保留 Linux payload（仅隐藏菜单项）：

```sh
scripts/make-boot.sh \
  --stock-boot stock_boot_a.img \
  --distro-boot linux-boot.img \
  --uefi-boot mu-elish.img \
  --uefi-dtb elish.dtb \
  --runtime out/runtime.bin \
  --default android \
  --out out/boot_a.img
```

彻底省略 Linux payload（UEFI-only）：

```sh
scripts/make-boot.sh \
  --stock-boot stock_boot_a.img \
  --uefi-boot mu-elish.img \
  --uefi-dtb elish.dtb \
  --runtime out/runtime.bin \
  --default android \
  --out out/boot_a-uefi-only.img
```

第二种模式不会把 Linux 内核、Linux DTB 或 initrd 写入 manifest。生成的 `.json` 报告中 `linux_payload_included` 应为 `false`，manifest 启动项应为 `Android`、`UEFI`、`uefi-dtb`、`Attached Shim`（如果 UEFI boot.img 本身没有 DTB 且未提供 `--uefi-dtb`，则省略 `uefi-dtb`）。

## 重要说明：UEFI 启动 Linux 的前提

隐藏 kShim 的 Linux 菜单项本身不会自动让 UEFI 发现 Armbian。Mu-Silicium/EDK2 的 UEFI 环境还必须有可启动的 Linux EFI 路径，例如：

- ESP 中安装并配置了 GRUB 或 systemd-boot 的 ARM64 EFI 应用；或
- 内核启用了 EFI stub，且 UEFI 能提供匹配的 DTB、initrd 和内核命令行；或
- 你使用的 UEFI 固件已经实现了对应的 Android boot image/厂商启动项加载器。

`--distro-boot` 生成的 Linux manifest 项不是自动注册到 UEFI Boot Manager 的 EFI 启动项。UEFI-only 模式会直接省略该项及其内核、DTB、initrd 数据，因此只有在已确认 Mu-Silicium 能通过自己的 EFI 启动路径启动 Linux 后才应使用这一模式。建议先通过 UEFI Boot Manager 手动验证 Linux 可启动，再生成并刷写不包含 Linux payload 的 `boot_a`。
