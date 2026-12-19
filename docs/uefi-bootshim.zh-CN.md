# UEFI BootShim 启动支持

本功能允许 kShim 菜单把 Android `boot.img` 中的 EDK2-MSM / Mu-Silicium BootShim 作为独立的 `FreeExec` 项启动。它不是普通 Linux 内核启动，也不是直接执行 `.efi` 文件。

## 输入镜像格式

当前识别两种带 ARM64 kernel header 的 BootShim 布局：

- EDK2-MSM：`EDK2-MSM` 标记位于 `0x40`，`UEFI_BASE` / `UEFI_SIZE` 位于 `0x48` / `0x50`，`_Start` 位于 `0x58`。
- Mu-Silicium：`FD_BASE` / `FD_SIZE` 位于 ARM64 Image header 的 `0x08` / `0x10`，`_Start` 位于 `0x40`，并验证其首条指令 `mov x4, x1`。此布局对应 `REQUIRES_KERNEL_HEADER=1`。

两种布局都要求：

- Android boot image 的 kernel 区域包含 `BootShim.bin + UEFI.fd`，可为 gzip 压缩数据。
- 入口第一条指令为 `adr x1, _Payload`；提取器解码该指令得到 FD 实际偏移，不使用固定偏移猜测。
- 第二条指令为无条件 `b _Start`，目标偏移必须与对应 BootShim 变体一致。
- FD 基址非零，FD 大小非零且 16 字节对齐，完整落在解压后的 payload 中。
- DTB 可以追加在 gzip member 之后，也可以位于 Android boot header v2 的独立 DTB 区域。若两种位置都存在，内容必须相同。

不符合以上结构的镜像会被拒绝。纯 `.efi` 应用、原始 `UEFI.fd`，以及不带 ARM64 kernel header 的 Mu-Silicium BootShim 当前不属于此接口支持范围。后者没有在固定头部字段中保存 `FD_BASE` / `FD_SIZE`，需要另行实现基于实际指令和字面量池的解析，不能猜测固件地址。

## 构建示例

```sh
python3 packer/make_boot.py \
  --stock-boot stock_boot_a.img \
  --distro-boot deepin-boot.img \
  --uefi-boot Mu-elish.img \
  --uefi-dtb elish-csot.dtb \
  --default uefi \
  --out out/boot_a-uefi.img
```

`--distro-boot` 仍用于生成 Linux 菜单项；`--uefi-boot` 额外生成 UEFI 菜单项。`--default uefi` 只改变默认选择，不会移除 Android 或 Linux 项。


`--distro-boot` 是可选参数：提供时会同时打包 kShim Linux 项；省略时则进入 UEFI-only 模式，Linux 内核、Linux DTB 和 initrd 都不会进入 `boot_a`。省略 Linux payload 时必须提供 `--uefi-boot`，且 `--default linux` 不可用。

保留 Linux 菜单项：

```sh
python3 packer/make_boot.py \
  --stock-boot boot_a-stock.img \
  --distro-boot linux-boot.img \
  --uefi-boot Mu-elish.img \
  --uefi-dtb elish-csot.dtb \
  --runtime build/kShimC.bin \
  --out boot_a-kshim.img \
  --default uefi
```

UEFI-only（不嵌入任何 Linux payload）：

```sh
python3 packer/make_boot.py \
  --stock-boot boot_a-stock.img \
  --uefi-boot Mu-elish.img \
  --uefi-dtb elish-csot.dtb \
  --runtime build/kShimC.bin \
  --out boot_a-uefi-only.img \
  --default android
```

在 UEFI-only 模式下，manifest 中不应出现 `Linux`、Linux DTB 或 `initrd` 条目。`--default uefi` 也可用，它会把默认选择指向动态计算后的 UEFI 索引；不再假设 UEFI 固定为 `Image-04`。


若 UEFI boot image 没有自带 DTB，可以显式提供：

```sh
  --uefi-dtb elish-uefi.dtb
```

如果 boot image 同时带有内嵌 DTB 和 `--uefi-dtb`，两者必须逐字节相同；不一致时停止打包。UEFI DTB 会作为独立 DTB manifest 条目保留，Linux 专用的 bootargs、initrd、simplefb、ramoops 和内存 overlay 修改不会应用到它。

## 运行时行为

- UEFI BootShim 被打包为 `Type=FreeExec`，入口偏移为 0，不进行 `CopyTo` 搬移。
- 运行时保留 UEFI payload DTB，不把它送入 Linux 的 DT handoff 修改流程。
- 只有 `Type=Linux` 的项目才会读取 `/chosen/armada,boot-stage`、`armada,root-medium` 等 Linux 菜单分类属性。`FreeExec` 即使附带 DTB，也保持自己的 manifest 名称（例如 `UEFI`），作为普通可执行项显示，不参与 Linux 系统槽位或设备型号过滤。
- Atlas 主页面左侧导航直接根据当前 manifest 菜单项动态生成，不再把 Android/Linux/高级启动/设置等操作固定绑定到 `0..6`。新增 UEFI 或其他启动项不会挤占“高级启动、设置、设备信息、重启、关机”的索引；主页面会显示独立的 UEFI 行，项目较多时可滚动。
- `FreeExec` 在菜单角色中标记为 UEFI 固件项，避免被 `CONFIG_KSHIM_MENU_SINGLE_LINUX` 的 UNKNOWN 项候选逻辑误当成第二个 Linux 内部系统。
- 选择 UEFI 项时，kShim 通过通用 ARM64 image 跳转路径进入 BootShim，并把该 DTB 作为 x0 传入。
- Linux 项仍按原来的 Linux 启动流程处理；其 DTB 可继续写入 Linux bootargs 和 initrd manifest 索引。

## 安全检查与设备验证

提取器会验证 BootShim 变体、入口 ADR/B 指令、FD 偏移、固件基址/大小和 payload 边界，但它无法仅凭 `boot.img` 判断目标设备的所有物理内存保留区。刷机前仍须确认镜像中的 FD base / size 与 Xiaomi Pad 5 Pro（elish）的实际内存布局匹配，并且目标范围不会覆盖 kShim、BootShim 源数据、DTB 或其他正在使用的内存。

修改 `vendor/kshim/src` 中的运行时代码或 Atlas 菜单布局后，必须重新构建 runtime；仅重新运行 `scripts/make-boot.sh` 不会更新 4 MiB runtime。建议先执行：

```sh
scripts/build_runtime.sh config/elish_defconfig out/runtime
scripts/make-boot.sh ... --runtime out/runtime.bin
```

`make-boot.sh` 会拒绝使用时间戳早于运行时源码/配置的旧 runtime，避免把新 manifest 与旧菜单程序打包到一起。

本补丁的自动化测试覆盖解析、提取、manifest 打包和 DTB 字节保持；真实 elish 启动、固件复制目标地址、显示/触控等硬件行为仍须在设备上验证。首次测试应保留可通过 Fastboot 恢复的原始 `boot_a` / `boot_b` 镜像，不要直接覆盖唯一可恢复的启动路径。
