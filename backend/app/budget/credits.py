"""Credit entries: "I added $10 on Dec 11" (Architecture.md section 3.3).

A credit stores
    amount_usd      the credits you typed on the billing page (this is what "$ left" counts)
    paid_total_usd  optional: the amount you paid, for your own records (never used in maths)
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, tzinfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Credit

PROVIDERS = ("anthropic", "openai")


def cents(x: float) -> float:
    return round(x + 0.0, 2)


def list_credits(db: Session, provider: str | None = None) -> Sequence[Credit]:
    """All credit entries, newest first."""
    query = select(Credit).order_by(Credit.added_on.desc(), Credit.id.desc())
    if provider:
        query = query.where(Credit.provider == provider)
    return db.scalars(query).all()


def save_credit(
    db: Session,
    credit: Credit | None,
    *,
    provider: str,
    amount_usd: float,
    added_on: date,
    paid_total_usd: float | None = None,
    note: str | None = None,
) -> Credit:
    """Create (credit=None) or update a credit entry and commit."""
    if credit is None:
        credit = Credit()
        db.add(credit)
    credit.provider = provider
    credit.amount_usd = cents(amount_usd)
    credit.paid_total_usd = None if paid_total_usd is None else cents(paid_total_usd)
    credit.added_on = added_on
    credit.note = note
    db.commit()
    return credit


BALANCE_NOTE = "Balance set to ${:.2f}"


def set_balance(
    db: Session,
    provider: str,
    balance_usd: float,
    today: date,
    now: datetime | None = None,
    tz: tzinfo | None = None,
) -> tuple[Credit | None, float]:
    """ "My balance is $X": add one adjustment entry so that "$ left" becomes exactly X.

    "$ left" = all credit entries - spending since the first entry's day, so the entry is
    X - (what "$ left" would be with an entry dated today). It can be negative (you have
    less than SuJu thought). Delete the entry to undo. Returns (entry or None, new $ left);
    None when SuJu already matches to the cent.
    """
    from app.budget.calculator import provider_budget  # here: calculator imports this module

    entry = save_credit(db, None, provider=provider, amount_usd=0, added_on=today)
    left = provider_budget(db, provider, now, tz).usd_left or 0.0
    amount = cents(balance_usd - left)
    if amount == 0:
        db.delete(entry)
        db.commit()
        return None, cents(left)
    entry.amount_usd = amount
    entry.note = BALANCE_NOTE.format(balance_usd)
    db.commit()
    return entry, cents(provider_budget(db, provider, now, tz).usd_left or 0.0)
