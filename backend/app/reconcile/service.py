"""Compare SuJu's own spend with the provider's official numbers, and save the result.

    run = run_reconcile(db, "anthropic", days=7)     # fetch, compare, store, return the run

How a check works (one provider):
  1. Read the admin key from the OS Keychain (app/reconcile/keys.py).
  2. Fetch the provider's daily cost + tokens per model (app/collectors/reconciler.py).
  3. Add up SuJu's usage_events for the same UTC days and models.
  4. Compare each (day, model) and each day total:
        match          difference is within the threshold
        mismatch       difference is bigger than BOTH thresholds ($ and %)  -> flagged
        suju_only      SuJu saw spend, the provider billed nothing          -> flagged
        provider_only  the provider billed spend SuJu never saw             -> flagged
        incomplete     the provider's data for this day isn't final yet     -> NOT flagged
        no_usage       nothing on either side (day totals only)
  5. Save a ReconcileRun with its ReconcileRows (app/db/models_reconcile.py).

Days are UTC days because both providers bucket their data by UTC day. (SuJu's
"spent today" uses your local day, so the two can look different near midnight.)
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.reconciler import OfficialData, OfficialRow, ProviderError, make_client
from app.cost.prices import normalize_model_id
from app.db.models import UsageEvent, utcnow
from app.db.models_reconcile import DAY_TOTAL, ReconcileRow, ReconcileRun
from app.reconcile import explain
from app.reconcile.keys import require_admin_key

# Defaults for flagging (both must be exceeded): 5 % AND 5 cents.
DEFAULT_THRESHOLD_PCT = Decimal("5")
DEFAULT_THRESHOLD_USD = Decimal("0.05")
# Provider data can take up to 24 h to land (Anthropic docs: "typically within 4 hours
# ... can take up to 24 hours"), so a day counts as final only 24 h after it ends.
PROVIDER_LAG = timedelta(hours=24)
MAX_DAYS = 365
ZERO = Decimal("0")


@dataclass
class SujuAgg:
    """SuJu's own numbers for one (UTC day, model)."""

    cost_usd: Decimal = ZERO  # priced events only
    tokens: int = 0
    messages: int = 0
    unpriced: int = 0  # events with cost_usd = NULL (unknown model / pricing error)


@dataclass
class Thresholds:
    pct: Decimal = DEFAULT_THRESHOLD_PCT
    usd: Decimal = DEFAULT_THRESHOLD_USD


# ---------------------------------------------------------------------------
# Step 3: SuJu's side
# ---------------------------------------------------------------------------


def day_range(days: int, now: datetime) -> tuple[date, date]:
    """The last `days` UTC days, ending today (UTC)."""
    days = max(1, min(MAX_DAYS, days))
    last = now.date()
    return last - timedelta(days=days - 1), last


def suju_totals(
    db: Session, provider: str, first: date, last: date
) -> dict[tuple[date, str], SujuAgg]:
    """Sum usage_events per (UTC day, normalised model) for one provider."""
    start = datetime.combine(first, datetime.min.time())  # naive UTC, like UsageEvent.ts
    end = datetime.combine(last + timedelta(days=1), datetime.min.time())
    events = db.scalars(
        select(UsageEvent).where(
            UsageEvent.provider == provider, UsageEvent.ts >= start, UsageEvent.ts < end
        )
    )
    out: dict[tuple[date, str], SujuAgg] = {}
    for e in events:
        agg = out.setdefault((e.ts.date(), normalize_model_id(e.model)), SujuAgg())
        agg.messages += 1
        agg.tokens += (
            e.input_tokens + e.output_tokens + e.cache_write_5m + e.cache_write_1h + e.cache_read
        )
        if e.cost_usd is None:
            agg.unpriced += 1
        else:
            # cost_usd is a float column (Phase 1); str() keeps its printed value exactly.
            agg.cost_usd += Decimal(str(e.cost_usd))
    return out


# ---------------------------------------------------------------------------
# Step 4: compare
# ---------------------------------------------------------------------------


def is_day_complete(day: date, now: datetime, refreshed: datetime | None) -> bool:
    """True when the provider's numbers for this UTC day should be final."""
    day_end = datetime.combine(day + timedelta(days=1), datetime.min.time())
    if day_end + PROVIDER_LAG > now:
        return False  # today, yesterday (until 24 h after midnight)
    if refreshed is not None and day_end > refreshed:
        return False  # the provider told us its data stops before this day ends
    return True


def _has_provider_usage(row: OfficialRow | None) -> bool:
    if row is None:
        return False
    return bool(row.cost_usd) or bool(row.tokens) or bool(row.requests)


def compare_one(
    provider: str,
    day: date,
    model: str,
    suju: SujuAgg,
    official: OfficialRow | None,
    complete: bool,
    th: Thresholds,
) -> ReconcileRow:
    """Build one ReconcileRow (not yet saved)."""
    has_suju = suju.messages > 0
    has_prov = _has_provider_usage(official)
    prov_cost = official.cost_usd if official else None
    if has_prov and prov_cost is None:
        prov_cost = ZERO  # tokens but no cost row: billed $0 as far as we know

    diff = diff_pct = None
    flagged = False
    if not complete:
        status = "incomplete"
    elif not has_suju and not has_prov:
        status = "no_usage"
    elif has_suju and not has_prov:
        status = "suju_only"
        flagged = suju.cost_usd > th.usd or suju.unpriced > 0
        diff = suju.cost_usd
    elif has_prov and not has_suju:
        status = "provider_only"
        flagged = prov_cost > th.usd
        diff = -prov_cost
    else:
        diff = suju.cost_usd - prov_cost
        if prov_cost != 0:
            diff_pct = (diff / prov_cost * 100).quantize(Decimal("0.01"))
        over_usd = abs(diff) > th.usd
        over_pct = diff_pct is None or abs(diff_pct) > th.pct
        flagged = over_usd and over_pct
        status = "mismatch" if flagged else "match"

    list_cost = official.list_cost_usd if official else None
    return ReconcileRow(
        day=day,
        model=model,
        status=status,
        flagged=flagged,
        complete=complete,
        suju_cost_usd=suju.cost_usd,
        provider_cost_usd=prov_cost if (has_prov or official is not None) else None,
        provider_list_cost_usd=list_cost,
        diff_usd=diff,
        diff_pct=diff_pct,
        suju_tokens=suju.tokens,
        provider_tokens=official.tokens if official else None,
        suju_messages=suju.messages,
        provider_requests=official.requests if official else None,
        suju_unpriced=suju.unpriced,
        explanation=explain.for_row(
            provider, status, suju.cost_usd, prov_cost, list_cost, suju.unpriced
        ),
    )


def _sum_official(rows: list[OfficialRow], day: date) -> OfficialRow | None:
    if not rows:
        return None
    total = OfficialRow(day=day, model=DAY_TOTAL)
    for r in rows:
        if r.cost_usd is not None:
            total.cost_usd = (total.cost_usd or ZERO) + r.cost_usd
        if r.list_cost_usd is not None:
            total.list_cost_usd = (total.list_cost_usd or ZERO) + r.list_cost_usd
        if r.tokens is not None:
            total.tokens = (total.tokens or 0) + r.tokens
        if r.requests is not None:
            total.requests = (total.requests or 0) + r.requests
    return total


def compare(
    provider: str,
    suju: dict[tuple[date, str], SujuAgg],
    official: OfficialData,
    first: date,
    last: date,
    now: datetime,
    th: Thresholds,
) -> list[ReconcileRow]:
    """All rows for a run: per (day, model) with usage, plus one total row per day."""
    rows: list[ReconcileRow] = []
    day = first
    while day <= last:
        complete = is_day_complete(day, now, official.data_refreshed_at)
        models = sorted(
            {m for (d, m) in suju if d == day} | {m for (d, m) in official.rows if d == day}
        )
        day_suju = SujuAgg()
        day_official: list[OfficialRow] = []
        for model in models:
            s = suju.get((day, model), SujuAgg())
            o = official.rows.get((day, model))
            rows.append(compare_one(provider, day, model, s, o, complete, th))
            day_suju.cost_usd += s.cost_usd
            day_suju.tokens += s.tokens
            day_suju.messages += s.messages
            day_suju.unpriced += s.unpriced
            if o is not None:
                day_official.append(o)
        total = compare_one(
            provider, day, DAY_TOTAL, day_suju, _sum_official(day_official, day), complete, th
        )
        rows.append(total)
        day += timedelta(days=1)
    return rows


# ---------------------------------------------------------------------------
# Steps 1-5 together
# ---------------------------------------------------------------------------


def run_reconcile(
    db: Session,
    provider: str,
    days: int = 7,
    *,
    thresholds: Thresholds | None = None,
    now: datetime | None = None,
    key_getter: Callable[[str], str] = require_admin_key,
    http_client: httpx.Client | None = None,
    sleep: Callable[[float], None] | None = None,
) -> ReconcileRun:
    """Fetch, compare and store one check. Returns the saved ReconcileRun.

    Raises keys.MissingKeyError (friendly message) when no admin key is stored.
    Provider/network errors don't raise: they are saved as a run with status "error".
    `http_client` and `sleep` exist so tests can plug in a fake transport.
    """
    th = thresholds or Thresholds()
    now = now or utcnow()
    first, last = day_range(days, now)
    admin_key = key_getter(provider)  # may raise MissingKeyError

    run = ReconcileRun(
        provider=provider,
        started_at=utcnow(),
        first_day=first,
        last_day=last,
        threshold_pct=th.pct,
        threshold_usd=th.usd,
    )
    kwargs: dict = {} if sleep is None else {"sleep": sleep}
    try:
        # Our own short-lived HTTP client unless a test passed one in.
        with httpx.Client(timeout=30.0) if http_client is None else _no_close(http_client) as c:
            official = make_client(provider, admin_key, client=c, **kwargs).fetch(first, last)
    except ProviderError as exc:
        run.status = "error"
        run.error = str(exc)
        run.finished_at = utcnow()
        db.add(run)
        db.commit()
        return run

    rows = compare(provider, suju_totals(db, provider, first, last), official, first, last, now, th)
    run.rows = rows
    run.provider_data_refreshed_at = official.data_refreshed_at
    day_totals = [r for r in rows if r.model == DAY_TOTAL]
    complete_totals = [r for r in day_totals if r.complete]
    run.incomplete_days = len(day_totals) - len(complete_totals)
    run.suju_total_usd = sum((r.suju_cost_usd for r in complete_totals), ZERO)
    run.provider_total_usd = sum((r.provider_cost_usd or ZERO for r in complete_totals), ZERO)
    run.flagged_count = sum(1 for r in rows if r.flagged and r.model != DAY_TOTAL)
    run.status = "ok"
    run.finished_at = utcnow()
    db.add(run)
    db.commit()
    return run


@contextmanager
def _no_close(client: httpx.Client) -> Iterator[httpx.Client]:
    """Use a caller's client without closing it afterwards."""
    yield client


def latest_run(db: Session, provider: str) -> ReconcileRun | None:
    return db.scalars(
        select(ReconcileRun)
        .where(ReconcileRun.provider == provider)
        .order_by(ReconcileRun.started_at.desc(), ReconcileRun.id.desc())
        .limit(1)
    ).first()


def run_to_dict(run: ReconcileRun) -> dict:
    """JSON-friendly view of a run (money as strings, so no float rounding in JSON)."""

    def money(x: Decimal | None) -> str | None:
        return None if x is None else str(x)

    return {
        "id": run.id,
        "provider": run.provider,
        "status": run.status,
        "error": run.error,
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "first_day": run.first_day.isoformat(),
        "last_day": run.last_day.isoformat(),
        "threshold_pct": money(run.threshold_pct),
        "threshold_usd": money(run.threshold_usd),
        "provider_data_refreshed_at": _iso(run.provider_data_refreshed_at),
        "suju_total_usd": money(run.suju_total_usd),
        "provider_total_usd": money(run.provider_total_usd),
        "flagged_count": run.flagged_count,
        "incomplete_days": run.incomplete_days,
        "tax_note": explain.TAX_NOTE,
        "rows": [
            {
                "day": r.day.isoformat(),
                "model": r.model,
                "is_day_total": r.model == DAY_TOTAL,
                "status": r.status,
                "flagged": r.flagged,
                "complete": r.complete,
                "suju_cost_usd": money(r.suju_cost_usd),
                "provider_cost_usd": money(r.provider_cost_usd),
                "provider_list_cost_usd": money(r.provider_list_cost_usd),
                "diff_usd": money(r.diff_usd),
                "diff_pct": money(r.diff_pct),
                "suju_tokens": r.suju_tokens,
                "provider_tokens": r.provider_tokens,
                "suju_messages": r.suju_messages,
                "provider_requests": r.provider_requests,
                "suju_unpriced": r.suju_unpriced,
                "explanation": r.explanation,
            }
            for r in run.rows
        ],
    }


def _iso(moment: datetime | None) -> str | None:
    """Naive UTC -> '2026-12-12T10:00:00Z'."""
    if moment is None:
        return None
    return moment.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")
