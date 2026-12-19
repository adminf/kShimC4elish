#!/usr/bin/env python3
"""Regenerate the Linux and UEFI 56x56 A8 icon maps in atlas_icons.h.

Requires Pillow and CairoSVG: python3 -m pip install Pillow CairoSVG
The runtime consumes only the generated C arrays; these packages are not
required when building kShim itself.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import cairosvg
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
HEADER = ROOT / "vendor/kshim/src/ui/atlas_icons.h"
ICON_DIR = ROOT / "assets/atlas"


def render_alpha(svg_path: Path) -> bytes:
    png = cairosvg.svg2png(url=str(svg_path), output_width=224, output_height=224)
    from io import BytesIO
    with Image.open(BytesIO(png)).convert("RGBA") as im:
        alpha = im.getchannel("A").resize((56, 56), Image.Resampling.LANCZOS)
        return alpha.tobytes()


def c_array(name: str, data: bytes) -> str:
    if len(data) != 56 * 56:
        raise ValueError(f"{name}: expected 3136 alpha bytes, got {len(data)}")
    lines = []
    for offset in range(0, len(data), 16):
        lines.append("  " + ", ".join(str(v) for v in data[offset:offset + 16]) + ",")
    return f"static const uint8_t {name}[56 * 56] = {{\n" + "\n".join(lines) + "\n};"


def replace_array(text: str, name: str, replacement: str) -> str:
    pattern = re.compile(
        rf"static const uint8_t {re.escape(name)}\[56 \* 56\] = \{{.*?\n\}};",
        re.DOTALL,
    )
    updated, count = pattern.subn(lambda _m: replacement, text, count=1)
    if count != 1:
        raise RuntimeError(f"could not locate exactly one {name} in {HEADER}")
    return updated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if generated arrays are stale")
    args = parser.parse_args()

    text = HEADER.read_text(encoding="utf-8")
    generated = {
        "AtlasIconLinuxMap": c_array("AtlasIconLinuxMap", render_alpha(ICON_DIR / "linux-modern.svg")),
        "AtlasIconUEFIMap": c_array("AtlasIconUEFIMap", render_alpha(ICON_DIR / "uefi-firmware-chip.svg")),
    }

    # Linux is replaced in place. UEFI is inserted before the first descriptor
    # following the gear array, with its own LVGL A8 descriptor.
    out = replace_array(text, "AtlasIconLinuxMap", generated["AtlasIconLinuxMap"])
    if "AtlasIconUEFIMap[56 * 56]" in out:
        out = replace_array(out, "AtlasIconUEFIMap", generated["AtlasIconUEFIMap"])
    else:
        gear_desc = "static const lv_image_dsc_t AtlasIconGear = {"
        pos = out.find(gear_desc)
        if pos < 0:
            raise RuntimeError("could not find AtlasIconGear descriptor insertion point")
        uefi_block = generated["AtlasIconUEFIMap"] + "\n" + (
            "static const lv_image_dsc_t AtlasIconUEFI = {\n"
            "  .header = {.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_A8, .w = 56, .h = 56, .stride = 56},\n"
            "  .data_size = sizeof(AtlasIconUEFIMap), .data = AtlasIconUEFIMap,\n"
            "};\n\n"
        )
        out = out[:pos] + uefi_block + out[pos:]

    out = out.replace("case KSHIM_MENU_ROLE_UEFI: return &AtlasIconGear;",
                      "case KSHIM_MENU_ROLE_UEFI: return &AtlasIconUEFI;")
    if out == text:
        print("Atlas icons are already up to date")
        return 0
    if args.check:
        print("Atlas icon header is stale; run tools/gen_atlas_icons.py", file=sys.stderr)
        return 1
    HEADER.write_text(out, encoding="utf-8")
    print(f"updated {HEADER.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
