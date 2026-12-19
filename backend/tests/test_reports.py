from datetime import UTC, date, timedelta, timezone

import pytest

from app.collectors.claude_code_watcher import import_all
from app.reports import day_bounds_utc, spent_on_day


def test_spent_on_day(db, projects_dir, book):
    import_all(db, projects_dir, book)
    s = spent_on_day(db, book, day=date(2026, 12, 12), tz=UTC)

    assert s.messages == 4  # A, B, C, D (E is on the 11th)
    assert s.total_cost_usd == pytest.approx(0.01004 + 0.02702 + 0.00085)
    assert s.unpriced_messages == 1 and s.unpriced_models == ["claude-imaginary-9"]

    by_model = {m.model: m for m in s.by_model}
    assert by_model["claude-opus-5-5"].messages == 2
    assert by_model["claude-opus-5-5"].cost_usd == pytest.approx(0.01004 + 0.02702)

    t = s.tokens
    assert t.input == 10 + 5 + 100 + 50
    assert t.output == 200 + 100 + 50 + 50
    assert t.cache_write_5m == 1000 + 1000 + 400
    assert t.cache_write_1h == 2000
    assert t.cache_read == 5000 + 20000
    assert t.thinking == 40

    # Breakdown by kind adds up to the total.
    assert sum(s.cost_by_kind.values()) == pytest.approx(s.total_cost_usd)
    # Opus reads: (5000+20000) x (4.00-0.20)/1M
    assert s.cache_read_savings == pytest.approx(25000 * 3.8 / 1e6)


def test_other_day_and_empty_day(db, projects_dir, book):
    import_all(db, projects_dir, book)
    s = spent_on_day(db, book, day=date(2026, 12, 11), tz=UTC)
    assert s.messages == 1 and s.total_cost_usd == pytest.approx(0.024)
    empty = spent_on_day(db, book, day=date(2020, 1, 1), tz=UTC)
    assert empty.messages == 0 and empty.total_cost_usd == 0


def test_day_bounds_respect_local_timezone():
    tz = timezone(timedelta(hours=5))
    start, end = day_bounds_utc(date(2026, 12, 12), tz)
    assert start.isoformat() == "2026-12-11T19:00:00"
    assert end.isoformat() == "2026-12-12T19:00:00"
