"""Estimates: method, history calibration, credits-only results, storage."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.cost.service import price_event
from app.db.models import Credit, UsageEvent, utcnow
from app.estimator.estimate import DEFAULT_PROFILE, YOUR_MIX, build_estimate, coverage
from app.estimator.history import profile_from_history
from app.estimator.plan import parse_plan
from app.estimator.service import estimate_text
from app.estimator.store import EstimateRecord

D = Decimal
IDEA = "Add a dark mode toggle to the settings page"  # 9 words -> size S, 12 tokens


def add_events(db, book, n, sessions, model="claude-sonnet-5-5", days_ago=1):
    """n synthetic priced events spread over `sessions` sessions."""
    ts = utcnow() - timedelta(days=days_ago)
    start = db.scalar(select(UsageEvent.id).order_by(UsageEvent.id.desc())) or 0
    for i in range(n):
        e = UsageEvent(
            source="claude_code",
            provider="anthropic",
            model=model,
            message_id=f"msg_test_{start + i}",
            session_id=f"sess_{i % sessions}",
            ts=ts,
            input_tokens=10,
            output_tokens=500,
            thinking_tokens=0,
            cache_write_5m=1_000,
            cache_write_1h=0,
            cache_read=20_000,
            web_search_requests=0,
        )
        price_event(e, book)
        db.add(e)
    db.commit()


def test_idea_with_default_profile_exact_numbers(db, book):
    """No history: a typical Claude Code step, S unit = 40 / 80 / 160 calls."""
    est = build_estimate(parse_plan(IDEA), DEFAULT_PROFILE, book, plan_tokens=12)

    assert (est.calls.low, est.calls.likely, est.calls.high) == (40, 80, 160)
    assert [m.model for m in est.models] == [
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
    ]
    opus = est.headline
    assert opus.model == "claude-opus-5-5"
    # Per call: 50 x $4 + 1,000 x $20 + 6,000 x $5 + 80,000 x $0.20 per million = $0.0662
    assert opus.per_call_usd == D("0.0662")
    # + the idea text read once: 12 input tokens x $4 / M = $0.000048
    assert opus.credits_usd.low == D("2.6480")
    assert opus.credits_usd.likely == D("5.2960")
    assert opus.credits_usd.high == D("10.5920")
    assert not hasattr(opus, "card_usd")  # credits only, no card / tax figures
    assert opus.tokens["likely"].cache_read == 80 * 80_000
    assert opus.tokens["likely"].input == 80 * 50 + 12
    assert est.models[1].per_call_usd == D("0.0331")  # Sonnet 5.5
    assert est.models[2].per_call_usd == D("0.0021")  # Haiku 5.5 (0.002055)
    assert est.summary == (
        "This idea ≈ $2.65 / $5.30 / $10.59 in credits (low / likely / high, Claude Opus 5.5)."
    )
    assert not any("tax" in line.lower() for line in est.assumptions + est.warnings)
    assert any("typical Claude Code step" in a for a in est.assumptions)


def test_plan_units_partial_and_done(db, book):
    text = (
        "| Phase | Delivers | Status |\n|---|---|---|\n"
        "| A | one | ✅ |\n| B | one, two, three, four, five | 🟡 |\n| C | one, two | |\n"
    )
    est = build_estimate(parse_plan(text), DEFAULT_PROFILE, book, plan_tokens=1_000)
    calls = {u.title: (u.calls.low, u.calls.likely, u.calls.high) for u in est.units}
    assert calls == {"A": (0, 0, 0), "B": (100, 200, 400), "C": (100, 200, 400)}
    assert est.calls.likely == 400
    # The plan is written to the cache once per remaining unit (2 x 1,000 tokens).
    assert est.headline.tokens["likely"].cache_write == 400 * 6_000 + 2_000


def test_unknown_model_is_skipped_with_warning(db, book):
    est = build_estimate(
        parse_plan(IDEA),
        DEFAULT_PROFILE,
        book,
        models=["claude-nonexistent-9", "claude-sonnet-5-5"],
        plan_tokens=12,
    )
    assert [m.model for m in est.models] == ["claude-sonnet-5-5"]
    assert any("claude-nonexistent-9" in w for w in est.warnings)
    with pytest.raises(ValueError):
        build_estimate(parse_plan(IDEA), DEFAULT_PROFILE, book, models=["nope"], plan_tokens=1)


def test_profile_from_history(db, book):
    assert profile_from_history(db, book).source == "default"  # empty database

    add_events(db, book, n=60, sessions=3)
    add_events(db, book, n=5, sessions=1, days_ago=200)  # too old, ignored
    p = profile_from_history(db, book)
    assert p.source == "history"
    assert p.calls_seen == 60
    assert (p.input_tokens, p.output_tokens, p.cache_write_5m, p.cache_read) == (
        10,
        500,
        1_000,
        20_000,
    )
    # Sonnet 5.5: 10 x 2 + 500 x 10 + 1,000 x 2.5 + 20,000 x 0.1 per M = $0.00952
    assert p.mix_cost_per_call.total == D("0.00952")
    assert p.mix_models == ["claude-sonnet-5-5 (100%)"]
    assert p.calls_scale == 1  # only 3 sessions, 8 needed


def test_history_rescales_calls_per_unit(db, book):
    add_events(db, book, n=8 * 40, sessions=8)  # median session = 40 calls
    p = profile_from_history(db, book)
    assert p.calls_scale == D("0.5")  # 40 / 200 = 0.2, limited to 0.5
    est = build_estimate(parse_plan(IDEA), p, book, plan_tokens=12)
    assert (est.calls.low, est.calls.likely, est.calls.high) == (20, 40, 80)
    assert any("scaled x0.5" in a for a in est.assumptions)


def test_your_mix_row_comes_first_with_history(db, book):
    add_events(db, book, n=60, sessions=3)
    res = estimate_text(db, book, IDEA, save=False)
    est = res.estimate
    assert est.headline.model == YOUR_MIX
    assert est.headline.per_call_usd == D("0.0095")
    # 80 calls x $0.00952 + 12 input tokens of Sonnet 5.5 ($2/M) = 0.761624
    assert est.headline.credits_usd.likely == D("0.7616")
    assert res.estimate_id is None


def test_saved_estimate_has_title_and_numbers_but_no_text(db, book):
    res = estimate_text(db, book, IDEA, title="Dark mode")
    row = db.get(EstimateRecord, res.estimate_id)
    assert row.idea_title == "Dark mode"
    assert row.full_text is None  # privacy: text not stored by default
    assert row.kind == "idea" and row.model == "claude-opus-5-5"
    assert row.likely_usd == pytest.approx(5.296)
    assert row.likely_tokens == res.estimate.headline.tokens["likely"].total


def test_full_text_only_with_opt_in(db, book):
    res = estimate_text(db, book, IDEA, store_full_text=True)
    assert db.get(EstimateRecord, res.estimate_id).full_text == IDEA


def test_credits_left_covers(db, book):
    add_events(db, book, n=60, sessions=3, days_ago=1)
    db.add(Credit(provider="anthropic", amount_usd=10.0, added_on=date.today() - timedelta(5)))
    db.commit()
    res = estimate_text(db, book, IDEA, save=False)
    covers = res.estimate.covers_left
    assert covers is not None
    # $10 - 60 x $0.00952 = $9.43 left
    assert covers.credits_usd == D("9.43")
    assert covers.times_high == int(D("9.43") // res.estimate.headline.credits_usd.low)


def test_coverage_helper():
    from app.estimator.estimate import Range

    r = Range(low=D("40"), likely=D("70"), high=D("110"))
    c = coverage(D("4629"), r, "plan")
    assert (c.times_low, c.times_high) == (42, 115)
    assert c.sentence == "$4,629.00 of credits covers this plan about 42-115 times."
    assert coverage(D("10"), Range(low=D(0), likely=D(0), high=D(0))) is None


def test_empty_or_huge_text_is_refused(db, book):
    with pytest.raises(ValueError):
        estimate_text(db, book, "   ")
    with pytest.raises(ValueError):
        estimate_text(db, book, "x" * 2_000_001)


def test_now_is_naive_utc():
    # The history window compares against naive UTC timestamps (how ts is stored).
    assert utcnow().tzinfo is None and isinstance(utcnow(), datetime)
