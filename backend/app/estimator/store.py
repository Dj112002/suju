"""The `estimates` table (Architecture.md section 6) and saving an estimate.

Privacy (section 7): only the TITLE is stored. The full idea / plan text is stored
only if you opt in (`store_full_text=True`). Work-unit titles and assumptions are
not stored either, since they come from the plan text.

Note: `app/db/models.py` doesn't have this table yet, so it is defined here on the
same `Base` (so `init_db` creates it once this module is imported) and created on
first save. `extend_existing=True` keeps it working if the table is later moved into
models.py; when that happens, delete the class here and import it from there.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Engine, Float, Integer, String, Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.models import Base, utcnow
from app.estimator.estimate import Estimate


class EstimateRecord(Base):
    __tablename__ = "estimates"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)  # UTC
    idea_title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(10))  # "idea" / "plan"
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(100))  # headline row, e.g. "your-mix"
    method_version: Mapped[str] = mapped_column(String(30))
    units: Mapped[int] = mapped_column(Integer)  # number of work units found

    low_tokens: Mapped[int] = mapped_column(Integer)
    likely_tokens: Mapped[int] = mapped_column(Integer)
    high_tokens: Mapped[int] = mapped_column(Integer)
    # Credits used (token cost), USD.
    low_usd: Mapped[float] = mapped_column(Float)
    likely_usd: Mapped[float] = mapped_column(Float)
    high_usd: Mapped[float] = mapped_column(Float)

    # Only filled when you opt in. NULL otherwise.
    full_text: Mapped[str | None] = mapped_column(Text)


def ensure_table(engine: Engine) -> None:
    """Create the `estimates` table if this database doesn't have it yet."""
    EstimateRecord.__table__.create(engine, checkfirst=True)


def save_estimate(
    db: Session, est: Estimate, *, full_text: str | None = None, store_full_text: bool = False
) -> EstimateRecord:
    """Store the numbers of an estimate. The text is kept only if store_full_text=True."""
    ensure_table(db.get_bind())
    h = est.headline
    record = EstimateRecord(
        idea_title=est.title[:200],
        kind=est.kind,
        provider=est.provider,
        model=h.model,
        method_version=est.method_version,
        units=len(est.units),
        low_tokens=h.tokens["low"].total,
        likely_tokens=h.tokens["likely"].total,
        high_tokens=h.tokens["high"].total,
        low_usd=float(h.credits_usd.low),
        likely_usd=float(h.credits_usd.likely),
        high_usd=float(h.credits_usd.high),
        full_text=full_text if store_full_text else None,
    )
    db.add(record)
    db.commit()
    return record


def get_estimate(db: Session, estimate_id: int) -> EstimateRecord | None:
    ensure_table(db.get_bind())
    return db.scalar(select(EstimateRecord).where(EstimateRecord.id == estimate_id))
