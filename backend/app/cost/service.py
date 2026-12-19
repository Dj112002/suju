"""Glue between the cost engine and the database.

price_event(event, book)     fill cost_usd / price_version / cost_status on one row
reprice(db, book)            re-price stored rows (after you edit prices.yaml)
sync_prices_table(db, book)  copy prices.yaml into the `prices` table
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cost.engine import PricingError, TokenUsage, compute_cost
from app.cost.prices import FoundPrice, PriceBook
from app.db.models import Price, UsageEvent


def usage_of(event: UsageEvent) -> TokenUsage:
    """The token numbers of a stored event, in the shape the engine wants."""
    return TokenUsage(
        input_tokens=event.input_tokens,
        output_tokens=event.output_tokens,
        cache_write_5m=event.cache_write_5m,
        cache_write_1h=event.cache_write_1h,
        cache_read=event.cache_read,
        web_search_requests=event.web_search_requests,
        speed=event.speed,
        inference_geo=event.inference_geo,
    )


def price_for_stored_event(event: UsageEvent, book: PriceBook) -> FoundPrice | None:
    """The exact price row a stored event was billed with (or None if unpriced)."""
    if event.price_version is None:
        return None
    return book.get(event.provider, event.model, event.price_version)


def price_event(event: UsageEvent, book: PriceBook) -> None:
    """Price one event in place. Unknown models get cost_usd=None, never $0."""
    found = book.lookup(event.provider, event.model, event.ts)
    if found is None:
        event.cost_usd = None
        event.price_version = None
        event.cost_status = "unknown_model"
        return
    try:
        breakdown = compute_cost(usage_of(event), found)
    except PricingError:
        event.cost_usd = None
        event.price_version = None
        event.cost_status = "pricing_error"
        return
    event.cost_usd = breakdown.total
    event.price_version = found.version
    event.cost_status = "ok"


def reprice(db: Session, book: PriceBook, only_unpriced: bool = True) -> int:
    """Re-price events. By default only the ones that could not be priced before.

    Returns how many events now have a different cost/status.
    """
    query = select(UsageEvent)
    if only_unpriced:
        query = query.where(UsageEvent.cost_status != "ok")
    changed = 0
    for event in db.scalars(query):
        before = (event.cost_usd, event.price_version, event.cost_status)
        price_event(event, book)
        if (event.cost_usd, event.price_version, event.cost_status) != before:
            changed += 1
    db.commit()
    return changed


def sync_prices_table(db: Session, book: PriceBook) -> None:
    """Upsert every model of every version from prices.yaml into the `prices` table."""
    existing = {(p.provider, p.model, p.version): p for p in db.scalars(select(Price))}
    for version in book.versions:
        for provider, prov in version.providers.items():
            for model_key, mp in prov.models.items():
                row = existing.get((provider, model_key, version.version))
                if row is None:
                    row = Price(provider=provider, model=model_key, version=version.version)
                    db.add(row)
                row.effective_from = version.effective_from
                row.price_in = mp.input
                row.price_out = mp.output
                row.price_cache_write_5m = mp.cache_write_5m
                row.price_cache_write_1h = mp.cache_write_1h
                row.price_cache_read = mp.cache_read
                row.extra = {
                    "fast": mp.fast.model_dump() if mp.fast else None,
                    "flex": mp.flex.model_dump() if mp.flex else None,
                    "us_geo_multiplier": mp.us_geo_multiplier,
                    "long_context": mp.long_context.model_dump() if mp.long_context else None,
                    "web_search_per_1000": prov.web_search_per_1000,
                }
                # A provider block may name its own source page (OpenAI does).
                row.source_url = prov.source_url or version.source_url
                row.checked_on = prov.checked_on or version.checked_on
    db.commit()
