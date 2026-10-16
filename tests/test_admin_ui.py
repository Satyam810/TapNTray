"""The admin Menus screen is the vendor menu editor pointed at another shop, not a second copy."""
import pathlib
import re

STATIC = pathlib.Path(__file__).resolve().parent.parent / "static"


def test_admin_menus_mounts_the_vendor_editor():
    admin = (STATIC / "admin" / "menus.js").read_text(encoding="utf-8")

    assert "import * as editor from '/dashboard/menu.js';" in admin
    assert "editor.mount(" in admin
    assert "/stock" not in admin and "bulk/price" not in admin      # no second editor here


def test_vendor_editor_paths_all_go_through_its_base():
    editor = (STATIC / "dashboard" / "menu.js").read_text(encoding="utf-8")

    # the only literal "/menu" path is the vendor default; every request uses ${base}
    assert re.findall(r"['`]/menu[^'`]*['`]", editor) == ["'/menu'", "'/menu'"]
    assert editor.count("${base}") >= 15
