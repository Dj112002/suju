"""Old databases lose the retired phone / tax tables and columns (app/db/session.py)."""

from sqlalchemy import inspect

from app.db.session import init_db, make_engine


def test_old_database_is_cleaned_and_still_works(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    with engine.begin() as conn:  # the shape a 2026-12-17 database had (relevant parts)
        conn.exec_driver_sql(
            "CREATE TABLE credits (id INTEGER PRIMARY KEY, provider VARCHAR(20) NOT NULL, "
            "amount_usd FLOAT NOT NULL, tax_usd FLOAT NOT NULL, paid_total_usd FLOAT, "
            "added_on DATE NOT NULL, note VARCHAR(255), created_at DATETIME NOT NULL)"
        )
        conn.exec_driver_sql(
            "INSERT INTO credits VALUES (1, 'anthropic', 10, 0.8, 10.8, '2026-12-11', NULL, "
            "'2026-12-11 10:00:00')"
        )
        for table in ("devices", "pairing_requests", "billing_settings"):
            conn.exec_driver_sql(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")

    init_db(engine)
    init_db(engine)  # safe to run again

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert not tables & {"devices", "pairing_requests", "billing_settings"}
    credit_cols = {c["name"] for c in insp.get_columns("credits")}
    assert "tax_usd" not in credit_cols and "paid_total_usd" in credit_cols
    estimate_cols = {c["name"] for c in insp.get_columns("estimates")}
    assert not estimate_cols & {"low_card_usd", "tax_rate", "card_fee_rate"}
    with engine.begin() as conn:  # the old row is kept, and new rows insert fine
        conn.exec_driver_sql(
            "INSERT INTO credits (provider, amount_usd, added_on, created_at) "
            "VALUES ('openai', 5, '2026-12-18', '2026-12-18 10:00:00')"
        )
        rows = conn.exec_driver_sql("SELECT amount_usd, paid_total_usd FROM credits").all()
    assert rows == [(10.0, 10.8), (5.0, None)]
