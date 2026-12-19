"""Splitting ideas and plan files into work units (app/estimator/plan.py)."""

from app.estimator.plan import (
    approx_tokens,
    count_items,
    looks_like_plan,
    parse_plan,
    size_for_items,
)

PHASE_TABLE_PLAN = """\
# Garden Planner

## How to use it

| Step | Phone | Laptop |
|---|---|---|
| 1. Open | tap | click |
| 2. Plant | drag | drag |

## Build order

| # | Phase | Delivers | Status |
|---|---|---|---|
| 0 | Seeds | Seed list | ✅ done |
| 1 | Beds | Bed editor, **sizes**, soil types (clay, sand, loam) | 🟡 editor done, soil pending |
| 2 | Calendar | Sowing dates, frost alerts, reminders, export, sharing | |
| 3 | Sync | Cloud backup + restore | |
"""


def test_phase_table_rows_become_units():
    plan = parse_plan(PHASE_TABLE_PLAN)
    assert plan.kind == "plan"
    assert plan.title == "Garden Planner"
    assert plan.method == "rows of the phase / build-order table"  # not the "Step" table
    by_title = {u.title: u for u in plan.units}
    assert list(by_title) == ["Seeds", "Beds", "Calendar", "Sync"]

    assert by_title["Seeds"].status == "done"
    beds = by_title["Beds"]
    assert beds.status == "partial"  # yellow circle wins over the word "done"
    assert beds.items == 3  # brackets don't count: editor, sizes, soil types
    assert beds.size == "M"
    assert by_title["Calendar"].items == 5 and by_title["Calendar"].size == "L"
    assert by_title["Sync"].items == 2  # "+" separates items
    assert [u.title for u in plan.remaining_units] == ["Beds", "Calendar", "Sync"]


def test_phase_headings_when_there_is_no_table():
    text = """# Plan
## Phase 1: Login
- form
- sessions
## Phase 2: Reports
- daily
## Glossary
- word
"""
    plan = parse_plan(text)
    assert plan.method == "'Phase ...' headings"
    assert [(u.title, u.size, u.items) for u in plan.units] == [
        ("Phase 1: Login", "M", 2),
        ("Phase 2: Reports", "S", 1),
    ]


def test_level_two_sections_skip_non_work_sections():
    text = """# Shop
## Catalogue
- list
- search
- filters
### Detail page
- photos
- reviews
## Checkout
- cart
## Open questions
- which bank?
## Glossary
- SKU
"""
    plan = parse_plan(text)
    assert plan.method == "level-2 (##) sections"
    # Sub-sections count towards their level-2 parent.
    assert [(u.title, u.items, u.size) for u in plan.units] == [
        ("Catalogue", 5, "L"),
        ("Checkout", 1, "S"),
    ]


def test_headings_inside_code_blocks_are_ignored():
    text = "# Tool\n## Build it\n- a\n```\n## not a heading\n```\n## Notes\n- x\n"
    assert [u.title for u in parse_plan(text).units] == ["Build it"]


def test_short_idea_is_one_unit_sized_by_words():
    plan = parse_plan("Add a dark mode toggle to the settings page")
    assert plan.kind == "idea"
    assert plan.title == "Add a dark mode toggle to the settings page"
    assert len(plan.units) == 1 and plan.units[0].size == "S"

    medium = parse_plan(" ".join(["word"] * 60))
    assert medium.units[0].size == "M"
    large = parse_plan(" ".join(["word"] * 200), kind="idea")
    assert large.units[0].size == "L"


def test_long_idea_title_is_shortened_and_can_be_overridden():
    plan = parse_plan("x" * 300)
    assert len(plan.title) == 80 and plan.title.endswith("...")
    assert parse_plan("anything", title="My idea").title == "My idea"


def test_plan_with_everything_done_has_nothing_left():
    text = "| Phase | Status |\n|---|---|\n| A | ✅ |\n| B | done |\n"
    plan = parse_plan(text)
    assert plan.remaining_units == []
    assert plan.notes


def test_count_items_and_sizes():
    assert count_items("FastAPI, login, credits/budget, summary, per-prompt table, settings") == 6
    assert count_items("Compare with provider usage/cost APIs") == 1
    assert count_items("One thing. Another thing.") == 2
    assert count_items("") == 1
    assert [size_for_items(n) for n in (1, 2, 4, 5)] == ["S", "M", "M", "L"]


def test_looks_like_plan():
    assert looks_like_plan("# A\n## B\n")
    assert looks_like_plan("| a | b |\n|---|---|\n| 1 | 2 |\n")
    assert not looks_like_plan("just a small idea")


def test_approx_tokens():
    assert approx_tokens("") == 0
    assert approx_tokens("abcd" * 100) == 100  # 400 chars / 4
    assert approx_tokens("a b c") == 4  # 3 words x 4/3 beats 5 chars / 4
