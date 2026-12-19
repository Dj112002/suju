"""Database connection helpers.

    engine = make_engine(path)          # open (and create) the SQLite file
    init_db(engine)                     # create missing tables
    SessionLocal = make_session_factory(engine)
    with SessionLocal() as db: ...      # like Flask-SQLAlchemy's db.session, but explicit

Phase 1 creates tables with `create_all` (no migrations yet). Alembic can be added in
Phase 2 when the schema starts to change.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Base


def make_engine(db_path: Path | str) -> Engine:
    """Create a SQLAlchemy engine for a SQLite file (the folder is created if needed).

    Pass ":memory:" for a throw-away in-memory database (tests).
    """
    if str(db_path) == ":memory:":
        url = "sqlite://"
    else:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{path}"
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        # WAL lets the dashboard read while the watcher writes (Phase 2).
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    return engine


def init_db(engine: Engine) -> None:
    """Create any tables that don't exist yet (from every phase)."""
    # Importing these modules registers their tables on Base. Done here (not at the top)
    # so the modules can import this file without a circular import.
    from app.db import models_reconcile, models_web  # noqa: F401  (Phases 2 and 7)
    from app.estimator import store  # noqa: F401  (Phase 6: estimates)

    Base.metadata.create_all(engine)
    drop_retired_schema(engine)


# Tables and columns from features that were removed (phone pairing; tax / card-limit
# helper, both 2026-12-18). Old databases still have them, and their NOT NULL columns
# would make new inserts fail, so they are dropped once. Safe to run every start.
RETIRED_TABLES = ("devices", "pairing_requests", "billing_settings")
RETIRED_COLUMNS = {
    "credits": ("tax_usd",),
    "estimates": (
        "low_card_usd",
        "likely_card_usd",
        "high_card_usd",
        "tax_rate",
        "card_fee_rate",
    ),
}


def drop_retired_schema(engine: Engine) -> None:
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as conn:
        for table in RETIRED_TABLES:
            conn.exec_driver_sql(f'DROP TABLE IF EXISTS "{table}"')
        for table, columns in RETIRED_COLUMNS.items():
            have = {row[1] for row in conn.exec_driver_sql(f'PRAGMA table_info("{table}")')}
            for column in columns:
                if column in have:
                    conn.exec_driver_sql(f'ALTER TABLE "{table}" DROP COLUMN "{column}"')


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)
