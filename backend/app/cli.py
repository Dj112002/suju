"""SuJu command line (Phase 1).

Run from the backend/ folder:
    .venv/bin/python -m app.cli import            # one-shot import of all Claude Code logs
    .venv/bin/python -m app.cli today             # "spent today" report
    .venv/bin/python -m app.cli today --date 2026-12-11
    .venv/bin/python -m app.cli watch             # import, then follow new usage live
    .venv/bin/python -m app.cli reprice           # re-price unpriced events (after editing prices)
    .venv/bin/python -m app.cli reprice --all     # re-price every event

Privacy: output shows only numbers, model names, times and project folder names.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, date
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from app.collectors.claude_code_watcher import IngestStats, import_all, watch_projects
from app.config import Settings, get_settings
from app.cost.prices import PriceBook, load_price_book
from app.cost.service import reprice, sync_prices_table
from app.db.session import init_db, make_engine, make_session_factory
from app.reports import DaySummary, spent_on_day

# ---------------------------------------------------------------------------
# Setup shared by all commands
# ---------------------------------------------------------------------------


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _open(settings: Settings) -> tuple[PriceBook, sessionmaker[Session]]:
    """Load prices, open the database, create tables, sync the prices table."""
    # SuJu must never write inside ~/.claude (Claude Code's folder).
    for forbidden in (Path.home() / ".claude", settings.claude_projects_dir):
        if _is_inside(settings.db_path, forbidden):
            sys.exit(f"Refusing to put the database inside {forbidden}. Change SUJU_DB_PATH.")

    book = load_price_book(settings.prices_file)
    engine = make_engine(settings.db_path)
    init_db(engine)
    session_factory = make_session_factory(engine)
    with session_factory() as db:
        sync_prices_table(db, book)
    return book, session_factory


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def money(x: float) -> str:
    return f"${x:,.4f}"


def num(n: int) -> str:
    return f"{n:,}"


def print_import_stats(stats: IngestStats) -> None:
    print(
        f"Read {stats.files_read} file(s), {num(stats.lines_read)} new line(s): "
        f"{stats.new_events} new message(s), {stats.updated_events} updated, "
        f"{stats.duplicates} duplicate(s) skipped, {stats.bad_lines} unreadable line(s)."
    )


def print_day_summary(s: DaySummary) -> None:
    print(f"SuJu - spent on {s.day.isoformat()} ({s.timezone_name})")
    print()
    if s.messages == 0:
        print("No usage recorded for this day.")
        return

    # Spend by model
    width = max(24, *(len(m.model) for m in s.by_model))
    print(f"{'Model':<{width}}  {'Messages':>8}  {'Cost (USD)':>12}")
    print("-" * (width + 24))
    for m in s.by_model:
        cost = money(m.cost_usd) if m.unpriced_messages < m.messages else "unknown"
        print(f"{m.model:<{width}}  {m.messages:>8}  {cost:>12}")
    print("-" * (width + 24))
    print(f"{'Total':<{width}}  {s.messages:>8}  {money(s.total_cost_usd):>12}")
    print()

    # Tokens by kind
    t = s.tokens
    rows = [
        ("Input", t.input, s.cost_by_kind["input"]),
        ("Output (incl. thinking)", t.output, s.cost_by_kind["output"]),
        ("Cache write, 5 min", t.cache_write_5m, s.cost_by_kind["cache_write_5m"]),
        ("Cache write, 1 hour", t.cache_write_1h, s.cost_by_kind["cache_write_1h"]),
        ("Cache read", t.cache_read, s.cost_by_kind["cache_read"]),
    ]
    print(f"{'Tokens by kind':<24}  {'Tokens':>14}  {'Cost (USD)':>12}")
    print("-" * 54)
    for label, tokens, cost in rows:
        print(f"{label:<24}  {num(tokens):>14}  {money(cost):>12}")
    if s.cost_by_kind["web_search"]:
        print(f"{'Web searches':<24}  {'':>14}  {money(s.cost_by_kind['web_search']):>12}")
    print("-" * 54)
    print(f"{'All tokens':<24}  {num(t.total):>14}")
    print(f"  (thinking tokens inside output: {num(t.thinking)})")
    print()

    # Cache savings
    print("Prompt caching vs. sending everything as normal input:")
    print(f"  saved by cheap cache reads   {money(s.cache_read_savings):>12}")
    print(f"  extra paid for cache writes  {money(s.cache_write_premium):>12}")
    print(f"  net saving                   {money(s.cache_net_savings):>12}")

    if s.unpriced_messages:
        print()
        print(
            f"WARNING: {s.unpriced_messages} message(s) could not be priced "
            f"(not in prices.yaml): {', '.join(s.unpriced_models)}"
        )
        print("  Their cost is NOT in the total. Add the model(s) to config/prices.yaml,")
        print("  then run: python -m app.cli reprice")


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_import(settings: Settings, _args: argparse.Namespace) -> int:
    book, session_factory = _open(settings)
    if not settings.claude_projects_dir.is_dir():
        print(f"Claude Code log folder not found: {settings.claude_projects_dir}")
        return 1
    with session_factory() as db:
        stats = import_all(db, settings.claude_projects_dir, book)
    print_import_stats(stats)
    return 0


def cmd_today(settings: Settings, args: argparse.Namespace) -> int:
    book, session_factory = _open(settings)
    day = date.fromisoformat(args.date) if args.date else None
    with session_factory() as db:
        summary = spent_on_day(db, book, day=day)
    print_day_summary(summary)
    return 0


def cmd_watch(settings: Settings, _args: argparse.Namespace) -> int:
    book, session_factory = _open(settings)
    projects_dir = settings.claude_projects_dir
    if not projects_dir.is_dir():
        print(f"Claude Code log folder not found: {projects_dir}")
        return 1

    with session_factory() as db:
        print("Catching up on existing logs...")
        print_import_stats(import_all(db, projects_dir, book))
        print(f"Spent today so far: {money(spent_on_day(db, book).total_cost_usd)}")

    def on_batch(stats: IngestStats) -> None:
        for e in stats.changed:
            local = e.ts.replace(tzinfo=UTC).astimezone()
            cost = money(e.cost_usd) if e.cost_usd is not None else f"unknown ({e.cost_status})"
            print(
                f"[{local:%H:%M:%S}] {e.model}  in={num(e.input_tokens)} "
                f"out={num(e.output_tokens)} cache_w={num(e.cache_write_5m + e.cache_write_1h)} "
                f"cache_r={num(e.cache_read)}  {cost}  ({e.project or '-'})"
            )
        if stats.changed:
            with session_factory() as db:
                print(f"  -> spent today: {money(spent_on_day(db, book).total_cost_usd)}")

    print(f"Watching {projects_dir} (Ctrl+C to stop)...")
    try:
        watch_projects(session_factory, projects_dir, book, on_batch=on_batch)
    except KeyboardInterrupt:
        pass
    print("Stopped.")
    return 0


def cmd_reprice(settings: Settings, args: argparse.Namespace) -> int:
    book, session_factory = _open(settings)
    with session_factory() as db:
        changed = reprice(db, book, only_unpriced=not args.all)
    print(f"Re-priced: {changed} event(s) changed.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="SuJu cost tracker")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("import", help="import all Claude Code logs once").set_defaults(func=cmd_import)

    today = sub.add_parser("today", help='show "spent today"')
    today.add_argument("--date", help="another local day, YYYY-MM-DD")
    today.set_defaults(func=cmd_today)

    sub.add_parser("watch", help="import, then follow new usage live").set_defaults(func=cmd_watch)

    rp = sub.add_parser("reprice", help="re-price events from config/prices.yaml")
    rp.add_argument("--all", action="store_true", help="re-price every event, not only unpriced")
    rp.set_defaults(func=cmd_reprice)
    return parser


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(settings or get_settings(), args)


if __name__ == "__main__":
    sys.exit(main())
