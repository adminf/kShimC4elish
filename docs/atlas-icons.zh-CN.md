# Atlas 菜单图标（elish）

## 当前图标方案

- Linux：现代简洁的企鹅线稿（`assets/atlas/linux-modern.svg`）。
- UEFI：固件模块与芯片组合线稿（`assets/atlas/uefi-firmware-chip.svg`）。
- 两者均生成 56×56 的 LVGL A8 Alpha Mask，由 Atlas 根据焦点/主题动态着色。
- UEFI 使用独立的 `AtlasIconUEFI` 资源，不再复用高级启动的齿轮图标。

## 重新生成 C 资源

SVG 是可编辑源文件，`atlas_icons.h` 是运行时实际使用的 C 资源。修改 SVG 后执行：

```bash
python3 -m pip install Pillow CairoSVG
python3 scripts/gen_atlas_icons.py
python3 scripts/gen_atlas_icons.py --check
```

Pillow 和 CairoSVG 只用于生成图标资源，不是正常编译或运行 kShim 的依赖。生成后重新构建 4 MiB runtime，再通过 `make-boot.sh --runtime out/runtime.bin` 打包。

## 约束

- 图标画布固定为 56×56；
- SVG 使用透明背景和单色描边/填充；
- 不要在 SVG 中烘焙蓝色、白色等主题颜色；
- 不要修改 LVGL descriptor 的 `LV_COLOR_FORMAT_A8`、宽高和 stride；
- Linux 继续映射 `KSHIM_MENU_ROLE_INTERNAL` / `KSHIM_MENU_ROLE_TF`；UEFI 只映射 `KSHIM_MENU_ROLE_UEFI`。
