from pathlib import Path
import re
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def test_linux_and_uefi_svg_sources_are_valid_56px_assets():
    for filename in ("linux-modern.svg", "uefi-firmware-chip.svg"):
        path = ROOT / "assets/atlas" / filename
        root = ET.parse(path).getroot()
        assert root.attrib.get("viewBox") == "0 0 56 56"
        assert root.attrib.get("width") == "56"
        assert root.attrib.get("height") == "56"


def test_linux_and_uefi_have_separate_lvgl_a8_descriptors():
    header = (ROOT / "vendor/kshim/src/ui/atlas_icons.h").read_text(encoding="utf-8")
    for name in ("AtlasIconLinuxMap", "AtlasIconUEFIMap"):
        match = re.search(
            rf"static const uint8_t {name}\[56 \* 56\] = \{{(.*?)\n\}};",
            header,
            re.S,
        )
        assert match, f"missing generated map {name}"
        values = re.findall(r"\b\d+\b", match.group(1))
        assert len(values) == 56 * 56
    assert "static const lv_image_dsc_t AtlasIconLinux" in header
    assert "static const lv_image_dsc_t AtlasIconUEFI" in header


def test_uefi_uses_chip_icon_and_advanced_keeps_gear():
    header = (ROOT / "vendor/kshim/src/ui/atlas_icons.h").read_text(encoding="utf-8")
    assert "case KSHIM_MENU_ROLE_UEFI: return &AtlasIconUEFI;" in header
    assert "case KSHIM_MENU_ROLE_ADVANCED: case KSHIM_MENU_ROLE_DEFAULT: return &AtlasIconGear;" in header
