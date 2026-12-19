"""Glue between the estimator logic and the database. Used by the CLI and the API.

estimate_text(db, book, text, ...)   estimate an idea or plan (and save it)
"""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.cost.prices import PriceBook
from app.estimator.estimate import Estimate, build_estimate
from app.estimator.history import credits_left, profile_from_history
from app.estimator.plan import Kind, approx_tokens, count_tokens_anthropic, parse_plan
from app.estimator.store import save_estimate

MAX_TEXT_CHARS = 2_000_000  # ~500k tokens; bigger than any sensible plan file


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class EstimateResult(_Frozen):
    estimate: Estimate
    estimate_id: int | None = None  # set when saved


def estimate_text(
    db: Session,
    book: PriceBook,
    text: str,
    *,
    title: str | None = None,
    kind: Kind | None = None,
    provider: str = "anthropic",
    models: list[str] | None = None,
    credits_left_usd: Decimal | None = None,
    save: bool = True,
    store_full_text: bool = False,
    exact_token_count: bool = False,
) -> EstimateResult:
    """Estimate an idea or a plan file. See estimate.py for the method."""
    if not text.strip():
        raise ValueError("the idea / plan text is empty")
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"the text is too long (max {MAX_TEXT_CHARS:,} characters)")

    plan = parse_plan(text, kind=kind, title=title)
    if exact_token_count:  # opt-in only: sends the text to Anthropic's count-tokens API
        plan_tokens, how = count_tokens_anthropic(text), "Anthropic count-tokens API"
    else:
        plan_tokens, how = approx_tokens(text), "local approximation, about ±20%"

    left = credits_left_usd if credits_left_usd is not None else credits_left(db, provider)
    est = build_estimate(
        plan,
        profile_from_history(db, book, provider),
        book,
        provider=provider,
        models=models,
        plan_tokens=plan_tokens,
        plan_tokens_method=how,
        credits_left=left,
    )

    estimate_id = None
    if save:
        record = save_estimate(db, est, full_text=text, store_full_text=store_full_text)
        estimate_id = record.id

    return EstimateResult(estimate=est, estimate_id=estimate_id)
