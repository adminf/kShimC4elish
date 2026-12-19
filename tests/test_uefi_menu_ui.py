from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_freeexec_has_a_distinct_uefi_menu_role():
    main = (ROOT / "vendor/kshim/src/core/main.c").read_text(encoding="utf-8")
    locale_h = (ROOT / "vendor/kshim/src/include/menu_locale.h").read_text(encoding="utf-8")
    locale_c = (ROOT / "vendor/kshim/src/core/menu_locale.c").read_text(encoding="utf-8")

    assert "entry->type == MF_ENTRY_TYPE_FREE_EXEC" in main
    assert "roles[count] = KSHIM_MENU_ROLE_UEFI" in main
    assert "KSHIM_MENU_ROLE_UEFI" in locale_h
    assert "[KSHIM_MENU_ROLE_UEFI]" in locale_c


def test_atlas_main_sidebar_uses_live_manifest_indexes():
    atlas = (ROOT / "vendor/kshim/src/ui/menu_atlas.h").read_text(encoding="utf-8")
    start = atlas.index("static void AtlasBuildNav(void)")
    end = atlas.index("static void AtlasBuildEnvironment(void)", start)
    main_nav = atlas[start:end]

    assert "if (mContext->UiPage == 0U)" in main_nav
    assert "i < mContext->EntryCount" in main_nav
    assert "(int)i, mContext->Roles[i]" in main_nav
    assert "mContext->Entries[i]" in main_nav
    assert "AtlasNavName(i)" not in main_nav.split("/* Subpages retain", 1)[0]


def test_main_sidebar_scrolls_when_manifest_has_many_entries():
    atlas = (ROOT / "vendor/kshim/src/ui/menu_atlas.h").read_text(encoding="utf-8")
    assert "lv_obj_set_scroll_dir(mAtlasSidebar, LV_DIR_VER)" in atlas
    assert "lv_obj_scroll_to_view(Focus, LV_ANIM_OFF)" in atlas


def test_atlas_main_nav_rows_are_transparent_until_focused():
    atlas = (ROOT / "vendor/kshim/src/ui/menu_atlas.h").read_text(encoding="utf-8")
    helper_start = atlas.index("static void AtlasNavRowStyle")
    helper_end = atlas.index("static lv_obj_t *AtlasRow", helper_start)
    helper = atlas[helper_start:helper_end]

    assert "lv_obj_set_style_bg_opa(Row, LV_OPA_TRANSP, 0)" in helper
    assert "LV_STATE_FOCUS_KEY" in helper
    assert "LV_STATE_CHECKED" in helper
    nav_start = atlas.index("static void AtlasBuildNav(void)")
    nav_end = atlas.index("static void AtlasBuildEnvironment(void)", nav_start)
    assert "AtlasNavRowStyle(Row)" in atlas[nav_start:nav_end]


def test_atlas_header_reserves_space_for_model_and_version_subtitle():
    atlas = (ROOT / "vendor/kshim/src/ui/menu_atlas.h").read_text(encoding="utf-8")
    assert "HeaderTextBottom = Margin / 2 + 76 + 40" in atlas
    assert "HeaderH < HeaderTextBottom + HeaderGap" in atlas
    assert "HeaderH = HeaderTextBottom + HeaderGap" in atlas


def test_elish_hides_non_base_linux_payloads_but_keeps_uefi_visible():
    main = (ROOT / "vendor/kshim/src/core/main.c").read_text(encoding="utf-8")
    kconfig = (ROOT / "vendor/kshim/src/Kconfig").read_text(encoding="utf-8")
    defconfig = (ROOT / "config/elish_defconfig").read_text(encoding="utf-8")

    guard = main.index("#if defined(CONFIG_KSHIM_MENU_HIDE_LINUX)")
    block = main[guard:main.index("#endif", guard)]
    assert "entry->type == MF_ENTRY_TYPE_LINUX" in block
    assert "MF_ENTRY_FLAG_BASE_IMAGE" in block
    assert "config KSHIM_MENU_HIDE_LINUX" in kconfig
    assert "CONFIG_KSHIM_MENU_HIDE_LINUX=y" in defconfig
    # The UEFI role is assigned after the Linux-only filter and FreeExec is
    # deliberately not matched by MF_ENTRY_TYPE_LINUX.
    assert "entry->type == MF_ENTRY_TYPE_FREE_EXEC" in main
