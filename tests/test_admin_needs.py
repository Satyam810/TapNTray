"""Admin Overview "Needs attention": one row per kind of problem (static/admin/needs.js).

needs.js has no imports and no DOM, so Node runs it directly here (GitHub's runners have Node).
"""
import json
import pathlib
import shutil
import subprocess

import pytest

STATIC = pathlib.Path(__file__).resolve().parent.parent / "static"
NEEDS = STATIC / "admin" / "needs.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the admin's JavaScript")


def run_needs(overview: dict, today: str = "2026-10-19") -> list[dict]:
    script = (f"import {{ needs, VISIBLE }} from {json.dumps(NEEDS.as_uri())};\n"
              f"console.log(JSON.stringify({{ rows: needs({json.dumps(overview)}, {json.dumps(today)}), visible: VISIBLE }}));")
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30,
                         check=True, encoding="utf-8")
    return json.loads(out.stdout)


def shops(n: int, prefix: str = "Shop") -> list[dict]:
    return [{"id": f"id-{i}", "name": f"{prefix} {i}"} for i in range(n)]


def test_many_shops_without_a_login_become_one_row_linking_to_vendors():
    result = run_needs({"shops_without_login": shops(48)})

    assert len(result["rows"]) == 1
    row = result["rows"][0]
    assert row["title"] == "48 shops have no vendor login"
    assert row["href"] == "#/vendors?missing=1"
    assert row["meta"].startswith("Shop 0, Shop 1, Shop 2 and 45 more.")


def test_a_single_problem_still_names_the_shop_and_opens_it():
    rows = run_needs({"shops_without_login": shops(1), "hours_not_set": shops(1, "Cafe")})["rows"]

    assert [r["title"] for r in rows] == ["Cafe 0 has no opening hours", "Shop 0 has no vendor login"]
    assert rows[0]["href"] == "#/shops?open=id-0"
    assert rows[1]["href"] == "#/vendors?missing=1&shop=id-0"


def test_every_kind_groups_and_keeps_its_order():
    overview = {
        "new_leads": 3,
        "hours_not_set": shops(4),
        "shops_without_login": shops(48),
        "route_without_account": shops(2),
        "trials_ending": [{"id": f"t{i}", "name": f"T{i}", "trial_ends_on": "2026-10-22", "next_plan": "commission",
                           "blocked": None if i else "no next plan"} for i in range(3)],
        "subscriptions_overdue": [{"shop_id": f"s{i}", "shop_name": f"S{i}", "amount_paise": 49900, "due_on": "2026-10-01"}
                                  for i in range(2)],
        "flagged_items": [{"shop_id": f"m{i}", "shop_name": f"M{i}", "problems": [{"message": "x"}]} for i in range(5)],
    }

    result = run_needs(overview)
    rows = result["rows"]

    assert [r["key"] for r in rows] == ["leads", "hours", "logins", "route", "trials", "subscriptions", "menus"]
    assert [r["title"] for r in rows] == [
        "3 new shop leads", "4 shops have no opening hours", "48 shops have no vendor login",
        "2 shops have no Razorpay linked account", "3 trials end within 7 days", "2 subscriptions overdue",
        "5 shops have menu problems"]
    assert rows[1]["href"] == "#/shops?filter=nohours"
    assert "1 shop can't switch by itself" in rows[4]["meta"]
    assert result["visible"] == 5          # the Overview shows five and puts the rest behind "Show all"


def test_nothing_to_do_is_an_empty_list():
    assert run_needs({})["rows"] == []
    assert run_needs({"shops_without_login": [], "new_leads": 0})["rows"] == []


def test_overview_and_vendors_use_the_grouped_rows():
    overview = (STATIC / "admin" / "overview.js").read_text(encoding="utf-8")
    vendors = (STATIC / "admin" / "vendors.js").read_text(encoding="utf-8")

    assert "import { needs, VISIBLE } from './needs.js';" in overview
    assert "rows.slice(VISIBLE)" in overview and "Show all" in overview
    assert "params.missing" in vendors and "staff_count" in vendors


def test_each_kind_has_a_count_tile_and_one_action():
    """Dashboards v6: grouped by kind, with the count, a tone for the tile and one button label."""
    rows = run_needs({"new_leads": 2, "shops_without_login": shops(48), "hours_not_set": shops(1)})["rows"]

    assert [(r["key"], r["count"], r["tone"], r["action"]) for r in rows] == [
        ("leads", 2, "new", "Call back"), ("hours", 1, "warn", "Set hours"), ("logins", 48, "late", "Add logins")]
