"""Turn work units into a low / likely / high cost range (Architecture.md 3.4).

The method, in four steps (every number used is listed in `Estimate.assumptions`):

  1. Work units (from plan.py), each sized S / M / L.
  2. Size -> number of API calls. One "call" is one billed response; in Claude Code a
     single prompt of yours usually makes many calls (one per tool step).
         S: 40 / 80 / 160     M: 100 / 200 / 400     L: 200 / 400 / 800   (low/likely/high)
     A half-done unit counts half. If your history has enough Claude Code sessions,
     these numbers are scaled so a medium unit matches your typical session length.
  3. Tokens per call = your own average from usage_events (input, output, cache writes,
     cache reads), or a typical Claude Code step when there is no history yet.
     The plan text itself is added once per unit as a cache write (Claude reads it).
  4. Tokens x price (prices.yaml, via the cost engine) per model, plus "your usual mix":
     your real average $ per call, which already includes the models you actually use,
     fast mode and US-only inference. The result is in credits (what leaves your balance).

The range comes from the number of calls, not from the tokens per call: over hundreds
of calls the average per call is stable, but how many calls a task takes is not.

Pure logic: no database, no network. history.py supplies the CallProfile.
"""

from __future__ import annotations

import math
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field

from app.cost.engine import CostBreakdown, PricingError, TokenUsage, compute_cost
from app.cost.prices import PriceBook
from app.estimator.plan import ParsedPlan

METHOD_VERSION = "estimator-v1"
SCENARIOS = ("low", "likely", "high")
FOUR_PLACES = Decimal("0.0001")
PICO = Decimal("1e-12")

# Step 2: API calls per work unit, (low, likely, high).
CALLS_PER_SIZE: dict[str, tuple[int, int, int]] = {
    "S": (40, 80, 160),
    "M": (100, 200, 400),
    "L": (200, 400, 800),
}
# Models compared when you don't pick any (current Opus / Sonnet / Haiku).
DEFAULT_MODELS = {"anthropic": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]}
YOUR_MIX = "your-mix"


def to_decimal(x: float | int | Decimal) -> Decimal:
    """float -> Decimal without float noise (0.1 -> Decimal('0.1'))."""
    return x if isinstance(x, Decimal) else Decimal(repr(x))


def engine_dollars(x: float) -> Decimal:
    """A dollar float from the cost engine -> Decimal, rounded to 12 places.

    The engine works in floats, so 10 x $2 / 1M comes back as 1.9999999999999998e-05.
    Rounding to a millionth of a millionth of a dollar removes that noise.
    """
    return to_decimal(x).quantize(PICO, rounding=ROUND_HALF_UP)


def _q(x: Decimal) -> Decimal:
    return x.quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class TokensByKind(_Frozen):
    input: int = 0
    output: int = 0  # includes thinking tokens
    cache_write: int = 0  # 5-minute + 1-hour cache writes
    cache_read: int = 0

    @computed_field
    @property
    def total(self) -> int:
        return self.input + self.output + self.cache_write + self.cache_read


class CostByKind(_Frozen):
    input: Decimal = Decimal(0)
    output: Decimal = Decimal(0)
    cache_write: Decimal = Decimal(0)
    cache_read: Decimal = Decimal(0)
    web_search: Decimal = Decimal(0)

    @computed_field
    @property
    def total(self) -> Decimal:
        return self.input + self.output + self.cache_write + self.cache_read + self.web_search

    @classmethod
    def from_breakdown(cls, b: CostBreakdown) -> CostByKind:
        return cls(
            input=engine_dollars(b.input),
            output=engine_dollars(b.output),
            cache_write=engine_dollars(b.cache_write_5m) + engine_dollars(b.cache_write_1h),
            cache_read=engine_dollars(b.cache_read),
            web_search=engine_dollars(b.web_search),
        )

    def scaled(self, factor: Decimal | int) -> CostByKind:
        return CostByKind(**{k: getattr(self, k) * factor for k in type(self).model_fields})

    def plus(self, other: CostByKind) -> CostByKind:
        return CostByKind(
            **{k: getattr(self, k) + getattr(other, k) for k in type(self).model_fields}
        )

    def rounded(self) -> CostByKind:
        return self.rounded_to(FOUR_PLACES)

    def rounded_to(self, step: Decimal) -> CostByKind:
        return CostByKind(
            **{
                k: getattr(self, k).quantize(step, rounding=ROUND_HALF_UP)
                for k in type(self).model_fields
            }
        )


class CallProfile(_Frozen):
    """The average single API call, from your history or a typical default."""

    input_tokens: int
    output_tokens: int
    cache_write_5m: int
    cache_write_1h: int
    cache_read: int
    source: Literal["history", "default"]
    calls_seen: int = 0  # how many past calls the averages come from
    sessions_seen: int = 0
    since: date | None = None
    # Your real average $ per call by kind (all your models, fast mode, US-only...).
    mix_cost_per_call: CostByKind | None = None
    mix_models: list[str] = []  # e.g. ["claude-opus-5-5 (92%)", ...]
    mix_top_model: str | None = None
    # Step 2 calibration: multiply calls per unit by this (1 = defaults).
    calls_scale: Decimal = Decimal(1)
    calls_scale_note: str | None = None

    def usage(self) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cache_write_5m=self.cache_write_5m,
            cache_write_1h=self.cache_write_1h,
            cache_read=self.cache_read,
        )


# A typical Claude Code agent step (one call) when there's no history yet: almost all
# context comes from the prompt cache, a little is written to it, output is short.
DEFAULT_PROFILE = CallProfile(
    input_tokens=50,
    output_tokens=1_000,
    cache_write_5m=6_000,
    cache_write_1h=0,
    cache_read=80_000,
    source="default",
)


class Range(_Frozen):
    low: Decimal
    likely: Decimal
    high: Decimal


class IntRange(_Frozen):
    low: int
    likely: int
    high: int


class UnitEstimate(_Frozen):
    title: str
    size: str
    items: int
    status: str
    calls: IntRange


class ModelEstimate(_Frozen):
    model: str  # prices.yaml key, or "your-mix"
    name: str
    tokens: dict[str, TokensByKind]  # "low" / "likely" / "high"
    credits_usd: Range  # token cost, taken from your credit balance
    likely_by_kind: CostByKind  # where the likely $ goes (input/output/cache)
    per_call_usd: Decimal


class Coverage(_Frozen):
    """How many times an amount of credits covers this estimate."""

    credits_usd: Decimal
    times_low: int  # if it turns out expensive (high estimate)
    times_high: int  # if it turns out cheap (low estimate)
    sentence: str


class Estimate(_Frozen):
    title: str
    kind: str
    provider: str
    method_version: str = METHOD_VERSION
    plan_tokens: int
    plan_tokens_method: str
    units: list[UnitEstimate]
    calls: IntRange
    models: list[ModelEstimate]
    headline: ModelEstimate
    profile: CallProfile
    assumptions: list[str]
    warnings: list[str]
    summary: str
    covers_left: Coverage | None = None


def unit_calls(size: str, weight: Decimal, scale: Decimal) -> IntRange:
    low, likely, high = (math.ceil(Decimal(n) * weight * scale) for n in CALLS_PER_SIZE[size])
    return IntRange(low=low, likely=likely, high=high)


def coverage(credits: Decimal, credit_range: Range, kind: str | None = None) -> Coverage | None:
    """How often `credits` pays for an estimate (None if the estimate is $0).

    Example: "$4,629.00 of credits covers this plan about 42-115 times".

    The low count uses the high estimate and the other way round.
    """
    if credit_range.high <= 0 or credit_range.low <= 0:
        return None
    lo = int(credits // credit_range.high)
    hi = int(credits // credit_range.low)
    span = f"{lo}" if lo == hi else f"{lo}-{hi}"
    if kind == "plan":
        tail = f"covers this plan about {span} times"
    elif kind == "idea":
        tail = f"covers about {span} ideas like this"
    else:
        tail = f"covers about {span} of these"
    return Coverage(
        credits_usd=credits,
        times_low=lo,
        times_high=hi,
        sentence=f"{money_str(credits)} of credits {tail}.",
    )


def build_estimate(
    plan: ParsedPlan,
    profile: CallProfile,
    book: PriceBook,
    *,
    provider: str = "anthropic",
    models: list[str] | None = None,
    plan_tokens: int,
    plan_tokens_method: str = "local approximation",
    on_day: date | None = None,
    credits_left: Decimal | None = None,
) -> Estimate:
    """Steps 2-4 of the method. See the module docstring."""
    on_day = on_day or date.today()
    warnings: list[str] = []
    remaining = plan.remaining_units

    # ---- Step 2: calls per unit --------------------------------------------
    units = [
        UnitEstimate(
            title=u.title,
            size=u.size,
            items=u.items,
            status=u.status,
            calls=unit_calls(u.size, u.weight, profile.calls_scale),
        )
        for u in plan.units
    ]
    calls = {s: sum(getattr(u.calls, s) for u in units) for s in SCENARIOS}

    # The plan / idea text is read once per remaining unit: a plan is written to the
    # cache (Claude Code keeps it in context), a short idea is plain input.
    reads = len(remaining)
    extra_usage = (
        TokenUsage(cache_write_5m=plan_tokens)
        if plan.kind == "plan"
        else TokenUsage(input_tokens=plan_tokens)
    )

    def tokens_for(n_calls: int) -> TokensByKind:
        p = profile
        return TokensByKind(
            input=n_calls * p.input_tokens + reads * extra_usage.input_tokens,
            output=n_calls * p.output_tokens,
            cache_write=n_calls * (p.cache_write_5m + p.cache_write_1h)
            + reads * extra_usage.cache_write_5m,
            cache_read=n_calls * p.cache_read,
        )

    tokens = {s: tokens_for(calls[s]) for s in SCENARIOS}

    def model_row(key: str, name: str, per_call: CostByKind, extra: CostByKind) -> ModelEstimate:
        by_kind = {s: per_call.scaled(calls[s]).plus(extra.scaled(reads)) for s in SCENARIOS}
        credits = Range(**{s: _q(by_kind[s].total) for s in SCENARIOS})
        return ModelEstimate(
            model=key,
            name=name,
            tokens=tokens,
            credits_usd=credits,
            likely_by_kind=by_kind["likely"].rounded(),
            per_call_usd=_q(per_call.total),
        )

    # ---- Step 4: price per model ---------------------------------------------
    rows: list[ModelEstimate] = []
    if profile.mix_cost_per_call is not None:
        top = book.lookup(provider, profile.mix_top_model or "", on_day)
        extra = CostByKind.from_breakdown(compute_cost(extra_usage, top)) if top else CostByKind()
        rows.append(model_row(YOUR_MIX, "Your usual mix", profile.mix_cost_per_call, extra))

    wanted = models or DEFAULT_MODELS.get(provider, [])
    for model in wanted:
        found = book.lookup(provider, model, on_day)
        if found is None:
            warnings.append(f"Unknown model '{model}' (not in prices.yaml); it was skipped.")
            continue
        try:
            per_call = CostByKind.from_breakdown(compute_cost(profile.usage(), found))
            extra = CostByKind.from_breakdown(compute_cost(extra_usage, found))
        except PricingError as exc:
            warnings.append(f"Couldn't price {model}: {exc}")
            continue
        rows.append(model_row(found.model_key, found.price.name, per_call, extra))

    if not rows:
        raise ValueError(f"No priced models for provider '{provider}'. Check prices.yaml.")
    headline = rows[0]
    if plan.notes:
        warnings.extend(plan.notes)

    covers = coverage(credits_left, headline.credits_usd, plan.kind) if credits_left else None
    assumptions = _assumptions(plan, profile, plan_tokens, plan_tokens_method, reads)
    return Estimate(
        title=plan.title,
        kind=plan.kind,
        provider=provider,
        plan_tokens=plan_tokens,
        plan_tokens_method=plan_tokens_method,
        units=units,
        calls=IntRange(**calls),
        models=rows,
        headline=headline,
        profile=profile,
        assumptions=assumptions,
        warnings=warnings,
        summary=summary_sentence(plan.kind, headline),
        covers_left=covers,
    )


def money_str(amount: Decimal) -> str:
    """$4,629.63 (always two decimals, with thousands separators)."""
    return f"${amount:,.2f}"


def summary_sentence(kind: str, row: ModelEstimate) -> str:
    """'Building this plan ≈ $40.00 / $70.00 / $110.00 in credits (low / likely / high, ...).'"""
    c = row.credits_usd
    trio = f"{money_str(c.low)} / {money_str(c.likely)} / {money_str(c.high)}"
    what = "Building this plan" if kind == "plan" else "This idea"
    return f"{what} ≈ {trio} in credits (low / likely / high, {row.name})."


def _assumptions(
    plan: ParsedPlan,
    profile: CallProfile,
    plan_tokens: int,
    plan_tokens_method: str,
    reads: int,
) -> list[str]:
    done = sum(1 for u in plan.units if u.status == "done")
    partial = sum(1 for u in plan.units if u.status == "partial")
    sizes = ", ".join(f"{k}: {lo}/{li}/{hi}" for k, (lo, li, hi) in CALLS_PER_SIZE.items())
    lines = [
        f"Work units: {len(plan.units)} found from {plan.method}"
        + (f"; {done} already done (left out)" if done else "")
        + (f"; {partial} partly done (counted as half)" if partial else "")
        + ".",
        "Unit size = number of deliverables: 1 = S, 2-4 = M, 5+ = L.",
        f"API calls per unit (low/likely/high) - {sizes}. One call = one billed response; "
        "in Claude Code one prompt makes many calls (one per tool step).",
    ]
    if profile.calls_scale != 1:
        lines.append(f"Calls per unit scaled x{profile.calls_scale}: {profile.calls_scale_note}")
    elif profile.calls_scale_note:
        lines.append(profile.calls_scale_note)
    p = profile
    per_call = (
        f"{p.input_tokens:,} input, {p.output_tokens:,} output (incl. thinking), "
        f"{p.cache_write_5m + p.cache_write_1h:,} cache write, {p.cache_read:,} cache read"
    )
    if p.source == "history":
        lines.append(
            f"Tokens per call: your own average over {p.calls_seen:,} priced calls since "
            f"{p.since}: {per_call}."
        )
        if p.mix_models:
            lines.append(f"Your usual mix: {', '.join(p.mix_models)}.")
    else:
        lines.append(
            f"Tokens per call: no usable history yet, so a typical Claude Code step is "
            f"assumed: {per_call}."
        )
    lines += [
        f"Plan text: {plan_tokens:,} tokens ({plan_tokens_method}), read once per remaining "
        f"unit ({reads}x).",
        "The range comes from the number of calls; the average tokens per call is kept fixed.",
        "Prices: API list prices from prices.yaml. With a Claude subscription instead of "
        "API credits, this is what the work would cost at API prices.",
    ]
    return lines
