"""Budget maths and SuJu's mood rules (Architecture.md sections 3.3, 3.4.1, 4.3).

All money here is made up; times use a fixed clock and UTC.
"""

from datetime import UTC, date, datetime, time, timedelta

import pytest
from pydantic import ValidationError

from app.budget.calculator import (
    budget_snapshot,
    daily_spend,
    percentile,
    prompts_left_range,
    provider_budget,
)
from app.budget.credits import save_credit
from app.budget.mood import (
    MoodInputs,
    MoodRules,
    QuietHours,
    compute_mood,
    load_mood_rules,
)
from app.config import BACKEND_DIR
from tests.web.web_helpers import add_event

NOW = datetime(2026, 6, 15, 12, 0, 0)  # naive UTC, like the database
RULES = MoodRules()


# ---------------------------------------------------------------------------
# Prompts-left range
# ---------------------------------------------------------------------------


def test_percentile():
    assert percentile([1.0], 0.5) == 1.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.5) == pytest.approx(2.5)
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.25) == pytest.approx(1.75)


def test_prompts_left_range():
    assert prompts_left_range(10, []) is None
    assert prompts_left_range(10, [0.0, 0.0]) is None  # free calls say nothing about cost

    r = prompts_left_range(10, [0.01, 0.02, 0.03, 0.04])
    assert r.average_cost_usd == pytest.approx(0.025) and r.sample_size == 4
    assert r.likely == 400  # 10 / 0.025
    assert r.low == int(10 / 0.0325)  # 75th percentile
    assert r.high == int(10 / 0.0175)  # 25th percentile
    assert r.low <= r.likely <= r.high

    # One huge prompt pulls the average above the 75th percentile: still ordered.
    skewed = prompts_left_range(10, [0.01] * 9 + [5.0])
    assert skewed.low <= skewed.likely <= skewed.high
    assert prompts_left_range(-3, [0.01]).likely == 0  # overspent -> 0, not negative


# ---------------------------------------------------------------------------
# Mood rules
# ---------------------------------------------------------------------------


def mood(**kw) -> str:
    base = {"now": NOW, "last_activity": NOW - timedelta(minutes=1)}
    return compute_mood(MoodInputs(**{**base, **kw}), RULES).mood


def test_mood_from_budget():
    assert mood() == "happy"  # no credits entered yet
    assert mood(fraction_left=0.9) == "happy"
    assert mood(fraction_left=0.41) == "happy"
    assert mood(fraction_left=0.40) == "worried"
    assert mood(fraction_left=0.10) == "worried"
    assert mood(fraction_left=0.09) == "broke"
    assert mood(fraction_left=-0.2) == "broke"  # overspent
    assert mood(fraction_left=0.9, days_left=0.5) == "worried"  # burning fast
    assert mood(fraction_left=0.9, days_left=3) == "happy"


def test_mood_surprised_for_a_few_seconds():
    expensive = {"newest_cost_usd": 0.84, "newest_seen_at": NOW - timedelta(seconds=1)}
    assert mood(fraction_left=0.9, **expensive) == "surprised"
    # Gone after ~4 seconds.
    later = {**expensive, "newest_seen_at": NOW - timedelta(seconds=5)}
    assert mood(fraction_left=0.9, **later) == "happy"
    # 3x the average also surprises, even if cheap.
    cheap = {"newest_cost_usd": 0.04, "average_cost_usd": 0.01, "newest_seen_at": NOW}
    assert mood(**cheap) == "surprised"
    assert mood(**{**cheap, "newest_cost_usd": 0.02}) == "happy"
    # Surprise beats everything else, even being broke.
    assert mood(fraction_left=0.01, **expensive) == "surprised"


def test_mood_sleepy():
    assert mood(last_activity=None) == "sleepy"  # never used
    assert mood(last_activity=NOW - timedelta(minutes=21)) == "sleepy"
    assert mood(last_activity=NOW - timedelta(minutes=19)) == "happy"
    assert mood(in_quiet_hours=True) == "sleepy"
    assert mood(fraction_left=0.3, in_quiet_hours=True) == "sleepy"
    # ...but being broke still shows.
    assert mood(fraction_left=0.05, in_quiet_hours=True) == "broke"


def test_quiet_hours():
    night = QuietHours(start=time(23, 0), end=time(7, 0))
    assert night.contains(time(23, 30)) and night.contains(time(3, 0))
    assert not night.contains(time(7, 0)) and not night.contains(time(12, 0))
    lunch = QuietHours(start=time(13, 0), end=time(14, 0))
    assert lunch.contains(time(13, 30)) and not lunch.contains(time(14, 30))
    assert not QuietHours(enabled=False).contains(time(3, 0))


def test_mood_rules_file(tmp_path):
    # The shipped pet.yaml holds the section 4.3 numbers (= the defaults).
    assert load_mood_rules(BACKEND_DIR / "config" / "pet.yaml") == MoodRules()
    assert load_mood_rules(tmp_path / "missing.yaml") == MoodRules()
    custom = tmp_path / "pet.yaml"
    custom.write_text("mood:\n  broke_below_fraction: 0.2\n")
    assert load_mood_rules(custom).broke_below_fraction == 0.2
    custom.write_text("mood:\n  broke_below_fraction: 0.5\n")  # above happy_above (0.4)
    with pytest.raises(ValidationError):
        load_mood_rules(custom)


# ---------------------------------------------------------------------------
# $ left, burn rate, days left (database)
# ---------------------------------------------------------------------------


def test_provider_budget(db):
    # Before the first credit: not counted against it.
    add_event(db, when=NOW - timedelta(days=3), cost=5.0)
    save_credit(db, None, provider="anthropic", amount_usd=10, added_on=date(2026, 6, 14))
    save_credit(
        db, None, provider="anthropic", amount_usd=5, paid_total_usd=5.4, added_on=date(2026, 6, 15)
    )
    add_event(db, when=NOW - timedelta(minutes=30), cost=0.5)
    add_event(db, when=NOW - timedelta(hours=5), cost=1.0)
    add_event(db, when=NOW - timedelta(hours=20), cost=1.5)
    add_event(db, when=NOW - timedelta(hours=2), cost=None, model="claude-imaginary-9")
    add_event(db, when=NOW - timedelta(hours=1), cost=9.0, provider="openai", model="gpt-x")

    pb = provider_budget(db, "anthropic", now=NOW, tz=UTC)
    assert pb.credits_usd == 15  # credits only: the $5.40 paid doesn't change $ left
    assert not hasattr(pb, "tax_usd") and not hasattr(pb, "paid_total_usd")
    assert pb.first_credit_on == date(2026, 6, 14)
    assert pb.spent_usd == pytest.approx(3.0)  # since June 14, anthropic only, priced only
    assert pb.unpriced_messages == 1
    assert pb.usd_left == pytest.approx(12.0) and pb.fraction_left == pytest.approx(0.8)

    assert pb.burn.last_1h_usd == pytest.approx(0.5)
    assert pb.burn.last_24h_usd == pytest.approx(3.0)
    assert pb.burn.last_7d_usd == pytest.approx(8.0)  # includes the older $5
    assert pb.burn.per_day_usd == pytest.approx(3.0) and pb.burn.basis == "24h"
    assert pb.days_left == pytest.approx(4.0)  # $12 at $3/day

    assert pb.prompts_left is not None and pb.prompts_left.sample_size == 4
    assert pb.prompts_left.likely == int(12 / 2.0)  # average of 5, 0.5, 1, 1.5
    assert pb.by_model[0].model == "claude-opus-5-5" and pb.by_model[0].messages == 4

    openai = provider_budget(db, "openai", now=NOW, tz=UTC)
    assert openai.usd_left is None and openai.prompts_left is None  # no credits entered
    assert openai.burn.last_1h_usd == pytest.approx(9.0)


def test_pace_falls_back_to_7_days(db):
    save_credit(db, None, provider="anthropic", amount_usd=10, added_on=date(2026, 6, 1))
    add_event(db, when=NOW - timedelta(days=3), cost=7.0)
    pb = provider_budget(db, "anthropic", now=NOW, tz=UTC)
    assert pb.burn.basis == "7d" and pb.burn.per_day_usd == pytest.approx(1.0)
    assert pb.days_left == pytest.approx(3.0)


def test_budget_snapshot_mood(db):
    snap = budget_snapshot(db, RULES, now=NOW, tz=UTC)
    assert snap.usd_left_total is None and snap.mood.mood == "sleepy"  # no usage at all
    assert [p.provider for p in snap.providers] == ["anthropic"]

    save_credit(db, None, provider="anthropic", amount_usd=10, added_on=date(2026, 6, 15))
    add_event(db, when=NOW - timedelta(minutes=5), cost=9.5, seen_at=NOW - timedelta(minutes=5))
    snap = budget_snapshot(db, RULES, now=NOW, tz=UTC)
    assert snap.usd_left_total == pytest.approx(0.5)
    assert snap.mood.mood == "broke" and "5%" in snap.mood.reason

    # Quiet hours (from the settings) make SuJu sleepy, unless it's broke.
    quiet = QuietHours(start=time(11, 0), end=time(13, 0))
    assert budget_snapshot(db, RULES, quiet, now=NOW, tz=UTC).mood.mood == "broke"


def test_new_expensive_prompt_surprises(db):
    save_credit(db, None, provider="anthropic", amount_usd=100, added_on=date(2026, 6, 15))
    for _ in range(5):
        add_event(db, when=NOW - timedelta(minutes=10), cost=0.01)
    add_event(db, when=NOW, cost=0.08, seen_at=NOW - timedelta(seconds=1))  # 8x average
    assert budget_snapshot(db, RULES, now=NOW, tz=UTC).mood.mood == "surprised"
    later = NOW + timedelta(seconds=10)
    assert budget_snapshot(db, RULES, now=later, tz=UTC).mood.mood == "happy"


def test_daily_spend(db):
    add_event(db, when=NOW - timedelta(days=1), cost=1.0)
    add_event(db, when=NOW - timedelta(days=1, hours=1), cost=0.5)
    add_event(db, when=NOW, cost=2.0)
    add_event(db, when=NOW - timedelta(days=30), cost=99.0)  # outside the window
    add_event(db, when=NOW, cost=None)  # unpriced: not added
    days = daily_spend(db, 3, now=NOW, tz=UTC)
    assert [d for d, _ in days] == [date(2026, 6, 13), date(2026, 6, 14), date(2026, 6, 15)]
    assert [c for _, c in days] == pytest.approx([0.0, 1.5, 2.0])


def test_user_activity_counts_like_a_prompt_for_sleepy(db):
    """The pet's "user active" report keeps SuJu awake on the dashboard too (same rule as pet)."""
    save_credit(db, None, provider="anthropic", amount_usd=10, added_on=date(2026, 6, 15))
    add_event(db, when=NOW - timedelta(hours=2), cost=1.0, seen_at=NOW - timedelta(hours=2))
    assert budget_snapshot(db, RULES, now=NOW, tz=UTC).mood.mood == "sleepy"  # no prompt for 2 h
    typing = NOW - timedelta(minutes=1)
    assert budget_snapshot(db, RULES, now=NOW, tz=UTC, user_active_at=typing).mood.mood == "happy"
    old = NOW - timedelta(minutes=25)
    assert budget_snapshot(db, RULES, now=NOW, tz=UTC, user_active_at=old).mood.mood == "sleepy"
