"""
Offline checks on 0004_menu_cleanup: the change set may only contain the approved safe rules,
and the pre-flight comparison must catch any difference. The Postgres run (fresh database,
apply, exact downgrade, pre-flight abort) is in tests/test_menu_cleanup_postgres.py.
"""
import importlib.util
import pathlib
import re
from collections import defaultdict

import pytest

MIGRATION = pathlib.Path(__file__).resolve().parent.parent / "alembic" / "versions" / "0004_menu_cleanup.py"
APPROVED_RULES = {
    "duplicate_category_copy", "same_category_duplicate", "trim_spaces", "all_caps_to_normal_case", "display_name",
    "display_name_spelling",
}


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (s or "").lower())).strip()


@pytest.fixture(scope="module")
def cleanup():
    spec = importlib.util.spec_from_file_location("menu_cleanup_0004", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def data(cleanup):
    return cleanup.load_data()


@pytest.fixture(scope="module")
def final_items(data):
    """Expected item rows with every change applied, in order."""
    items = {k: dict(v, display_name=None) for k, v in data["expected_items"].items()}
    for c in data["changes"]:
        if c["table"] == "menu_items":
            items[c["id"]][c["column"]] = c["new"]
    return items


def changes_of(data, rule=None, column=None):
    return [c for c in data["changes"] if (rule is None or c["rule"] == rule) and (column is None or c["column"] == column)]


def test_only_approved_rules_and_columns(cleanup, data):
    assert {c["rule"] for c in data["changes"]} <= APPROVED_RULES
    assert all((c["table"], c["column"]) in cleanup.ALLOWED_COLUMNS for c in data["changes"])
    # Prices are never touched; vendors fix prices themselves
    assert not any(c["column"] == "current_price" for c in data["changes"])


def test_every_change_targets_a_row_the_preflight_checks(data):
    for c in data["changes"]:
        expected = data["expected_items"] if c["table"] == "menu_items" else data["expected_categories"]
        assert c["id"] in expected, c


def test_deactivations_only_switch_active_rows_off_and_never_twice(data):
    deactivations = changes_of(data, column="is_active")
    assert deactivations
    assert all(c["old"] is True and c["new"] is False for c in deactivations)
    for c in deactivations:
        expected = data["expected_items"] if c["table"] == "menu_items" else data["expected_categories"]
        assert expected[c["id"]]["is_active"] is True
    ids = [(c["table"], c["id"]) for c in deactivations]
    assert len(ids) == len(set(ids))


def test_duplicate_category_copies(data):
    cat_changes = [c for c in changes_of(data, rule="duplicate_category_copy") if c["table"] == "categories"]
    copies = {c["id"] for c in cat_changes}
    assert len(copies) == 3
    item_changes = [c for c in changes_of(data, rule="duplicate_category_copy") if c["table"] == "menu_items"]
    assert item_changes
    assert all(data["expected_items"][c["id"]]["category_id"] in copies for c in item_changes)


def test_same_category_duplicates_keep_one_identical_active_row(data, final_items):
    for c in changes_of(data, rule="same_category_duplicate"):
        row = data["expected_items"][c["id"]]
        kept = [
            other for oid, other in final_items.items()
            if oid != c["id"] and other["is_active"]
            and other["category_id"] == row["category_id"]
            and norm(other["name"]) == norm(row["name"]) and norm(other["variant"]) == norm(row["variant"])
            and other["price"] == row["price"]
        ]
        assert kept, f"no identical active row kept for {c['id']}"


def test_trim_spaces_changes_only_whitespace(data):
    for c in changes_of(data, rule="trim_spaces"):
        assert c["new"] == (re.sub(r"\s{2,}", " ", c["old"].strip()) or None)


def test_all_caps_changes_follow_the_migrations_normal_case_rule(cleanup, data):
    caps = changes_of(data, rule="all_caps_to_normal_case")
    assert caps
    for c in caps:
        assert cleanup.is_all_caps(c["old"])
        assert c["new"] == cleanup.normal_case(c["old"])
        assert c["old"].lower() == c["new"].lower()  # only the case changes


@pytest.mark.parametrize("before, after", [
    ("GREEN TEA (200ML)", "Green Tea (200ML)"),
    ("CHAT TIKKI", "Chat Tikki"),
    ("MAKHANI PANNER SUB", "Makhani Panner Sub"),  # spelling is fixed in display_name only
    ("POPCORN SALTED (HALF)", "Popcorn Salted (Half)"),
    ("KFC STYLE BBQ WINGS (2PC)", "KFC Style BBQ Wings (2PC)"),
    ("BH CHICKEN 65", "BH Chicken 65"),
    ("COLA 1L", "Cola 1L"),
    ("PANEER 500G", "Paneer 500G"),
    ("SALT-PEPPER FRIES", "Salt-Pepper Fries"),
])
def test_normal_case_examples(cleanup, before, after):
    assert cleanup.normal_case(before) == after


@pytest.mark.parametrize("before, after", [
    ("Makhani Panner Sub", "Makhani Paneer Sub"),
    ("SPICEY PANNER", "SPICY PANEER"),
    ("veg sandwhich", "veg sandwich"),
    ("Pannerkebab", "Pannerkebab"),  # whole words only
    ("Biriyani", "Biriyani"),        # regional spellings are not "fixed"
])
def test_fix_spelling_examples(cleanup, before, after):
    assert cleanup.fix_spelling(before) == after


def test_full_names_are_never_respelled(data):
    # name changes are only whitespace or letter case; spelling fixes go to display_name
    for c in changes_of(data, column="name"):
        assert re.sub(r"\s+", " ", c["old"].strip()).lower() == c["new"].lower()


def test_display_names_fit_and_are_unique_in_their_category(cleanup, data, final_items):
    names = changes_of(data, column="display_name")
    assert names
    assert {c["rule"] for c in names} == {"display_name", "display_name_spelling"}
    for c in names:
        assert c["old"] is None
        assert 0 < len(c["new"]) <= 24
        name = final_items[c["id"]]["name"]
        if c["rule"] == "display_name":
            assert len(name) > 24
        else:
            assert len(name) <= 24
            assert c["new"] == cleanup.fix_spelling(name) != name
    shown = defaultdict(list)
    for item in final_items.values():
        if item["is_active"]:
            text = (item["display_name"] or item["name"]).lower()
            shown[(item["category_id"], norm(item["variant"]), text)].append(norm(item["name"]))
    clashes = {k: v for k, v in shown.items() if len(set(v)) > 1}
    assert clashes == {}


# ── pre-flight comparison ─────────────────────────────────

def test_compare_rows_accepts_identical_rows(cleanup):
    expected = {"a": {"name": "Veg Roll", "variant": None, "price": "50.00", "is_active": True}}
    actual = {"a": {"name": "Veg Roll", "variant": None, "price": "50.00", "is_active": True, "extra": 1}}

    assert cleanup.compare_rows("menu_item", expected, actual) == []


def test_compare_rows_reports_missing_and_changed_rows(cleanup):
    expected = {
        "a": {"name": "Veg Roll", "price": "50.00", "is_active": True},
        "b": {"name": "Egg Roll", "price": "60.00", "is_active": True},
    }
    actual = {"a": {"name": "Veg Roll", "price": "55.00", "is_active": False}}

    problems = cleanup.compare_rows("menu_item", expected, actual)

    assert "menu_item b is missing" in problems
    assert any("a: price is '55.00'" in p for p in problems)
    assert any("a: is_active is False" in p for p in problems)


def test_to_text_normalises_values(cleanup):
    assert cleanup.to_text(True) == "true"
    assert cleanup.to_text(False) == "false"
    assert cleanup.to_text(None) is None
    assert cleanup.to_text("x") == "x"
