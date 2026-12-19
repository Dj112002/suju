"""SuJu reconciliation CLI (Phase 7).

Run from the backend/ folder:
    .venv/bin/python -m app.reconcile                       # last 7 UTC days, all providers
    .venv/bin/python -m app.reconcile --days 14 --provider anthropic
    .venv/bin/python -m app.reconcile --all-rows            # also list every model row
    .venv/bin/python -m app.reconcile show                  # last saved check (no fetching)
    .venv/bin/python -m app.reconcile set-key anthropic     # store an admin key (OS Keychain)
    .venv/bin/python -m app.reconcile delete-key anthropic  # remove it again

Keys are typed into a hidden prompt (getpass) and stored only in the OS Keychain.
They are never printed, logged, written to files or put in the database.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from decimal import Decimal
from pathlib import Path

import httpx
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db.models_reconcile import DAY_TOTAL, ReconcileRun, ensure_reconcile_tables
from app.db.session import init_db, make_engine, make_session_factory
from app.reconcile import explain, keys
from app.reconcile.service import (
    DEFAULT_THRESHOLD_PCT,
    DEFAULT_THRESHOLD_USD,
    Thresholds,
    latest_run,
    run_reconcile,
)

STATUS_LABEL = {
    "match": "ok",
    "mismatch": "DIFFERENT",
    "suju_only": "ONLY IN SUJU",
    "provider_only": "ONLY AT PROVIDER",
    "incomplete": "not final yet",
    "no_usage": "-",
}


def open_db(settings: Settings) -> sessionmaker[Session]:
    """Open the SQLite database and make sure the reconcile tables exist."""
    claude_dir = (Path.home() / ".claude").resolve()
    if settings.db_path.resolve().is_relative_to(claude_dir):
        sys.exit("Refusing to put the database inside ~/.claude. Change SUJU_DB_PATH.")
    engine = make_engine(settings.db_path)
    init_db(engine)
    ensure_reconcile_tables(engine)
    return make_session_factory(engine)


# ---------------------------------------------------------------------------
# Printing
# ---------------------------------------------------------------------------


def money(x: Decimal | None) -> str:
    return "-" if x is None else f"${x:,.4f}"


def signed(x: Decimal | None) -> str:
    if x is None:
        return "-"
    return f"{'+' if x >= 0 else '-'}${abs(x):,.4f}"


def print_run(run: ReconcileRun, all_rows: bool = False) -> None:
    print(
        f"SuJu vs {run.provider} - UTC days {run.first_day.isoformat()} .. "
        f"{run.last_day.isoformat()}"
    )
    if run.status == "error":
        print(f"  Could not check: {run.error}")
        return
    if run.provider_data_refreshed_at:
        print(
            f"  {run.provider}'s data is complete up to "
            f"{run.provider_data_refreshed_at:%Y-%m-%d %H:%M} UTC"
        )
    print(
        f"  Flag when the difference is over {run.threshold_pct}% AND over "
        f"{money(run.threshold_usd)}"
    )
    print()

    header = f"{'Day (UTC)':<11} {'SuJu':>12} {run.provider.capitalize():>12} {'Diff':>12}  Status"
    print(header)
    print("-" * (len(header) + 6))
    for r in run.rows:
        if r.model != DAY_TOTAL:
            continue
        label = STATUS_LABEL.get(r.status, r.status)
        if r.flagged:
            label += "  <-- check"
        print(
            f"{r.day.isoformat():<11} {money(r.suju_cost_usd):>12} "
            f"{money(r.provider_cost_usd):>12} {signed(r.diff_usd):>12}  {label}"
        )
    print("-" * (len(header) + 6))
    complete_days = (run.last_day - run.first_day).days + 1 - run.incomplete_days
    print(
        f"Totals over {complete_days} final day(s): SuJu {money(run.suju_total_usd)}, "
        f"{run.provider} {money(run.provider_total_usd)}"
    )
    if run.incomplete_days:
        print(
            f"{run.incomplete_days} recent day(s) are not final yet at {run.provider} "
            "(their data lags by up to a day), so they are not checked."
        )

    model_rows = [r for r in run.rows if r.model != DAY_TOTAL]
    shown = model_rows if all_rows else [r for r in model_rows if r.flagged]
    if shown:
        print()
        print("Per model:" if all_rows else f"Differences to check ({len(shown)}):")
        for r in shown:
            tokens = f"tokens SuJu {r.suju_tokens:,} / {run.provider} " + (
                f"{r.provider_tokens:,}" if r.provider_tokens is not None else "-"
            )
            print(
                f"  {r.day.isoformat()}  {r.model}: SuJu {money(r.suju_cost_usd)} vs "
                f"{money(r.provider_cost_usd)} ({STATUS_LABEL.get(r.status, r.status)}; {tokens})"
            )
            if r.explanation and (r.flagged or all_rows):
                print(f"      {r.explanation}")
    elif run.flagged_count == 0 and complete_days > 0:
        print()
        print("No differences above the threshold on the final days.")
    print()
    print(explain.TAX_NOTE)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_run(args, settings: Settings, http_client: httpx.Client | None) -> int:
    providers = list(keys.PROVIDERS) if args.provider == "all" else [args.provider]
    thresholds = Thresholds(pct=Decimal(args.threshold_pct), usd=Decimal(args.threshold_usd))
    session_factory = open_db(settings)
    ran = 0
    for i, provider in enumerate(providers):
        if i:
            print("\n" + "=" * 60 + "\n")
        try:
            with session_factory() as db:
                run = run_reconcile(
                    db,
                    provider,
                    days=args.days,
                    thresholds=thresholds,
                    http_client=http_client,
                )
                print_run(run, all_rows=args.all_rows)
                if run.status == "ok":
                    ran += 1
        except keys.MissingKeyError as exc:
            print(str(exc))
        except keys.KeychainUnavailableError as exc:
            print(str(exc))
    return 0 if ran else 1


def cmd_show(args, settings: Settings) -> int:
    providers = list(keys.PROVIDERS) if args.provider == "all" else [args.provider]
    session_factory = open_db(settings)
    found = 0
    with session_factory() as db:
        for provider in providers:
            run = latest_run(db, provider)
            if run is None:
                print(f"No saved check for {provider} yet. Run: python -m app.reconcile")
                continue
            found += 1
            print_run(run, all_rows=args.all_rows)
            print()
    return 0 if found else 1


def cmd_set_key(args) -> int:
    provider = args.key_provider
    print(f"SuJu needs {keys.KEY_HELP[provider]}")
    print("The key is stored only in your OS Keychain (service 'suju').")
    key = getpass.getpass(f"Paste your {provider} admin key (typing is hidden): ").strip()
    if not key:
        print("No key entered; nothing saved.")
        return 1
    if not keys.looks_like_admin_key(provider, key):
        print(
            f"Warning: this doesn't look like a {provider} admin key (expected it to start "
            f"with '{keys.KEY_PREFIX[provider]}'). Saving anyway; if the check says the key "
            "was rejected, create an admin key and run set-key again."
        )
    try:
        keys.set_admin_key(provider, key)
    except keys.KeychainUnavailableError as exc:
        print(str(exc))
        return 1
    print(f"Saved. Account '{provider}-admin-key' in the OS Keychain, service 'suju'.")
    return 0


def cmd_delete_key(args) -> int:
    provider = args.key_provider
    try:
        removed = keys.delete_admin_key(provider)
    except keys.KeychainUnavailableError as exc:
        print(str(exc))
        return 1
    print(f"Removed the {provider} admin key." if removed else f"No {provider} key was stored.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.reconcile",
        description="Compare SuJu's spend with the providers' official usage/cost numbers.",
    )
    parser.add_argument("--days", type=int, default=7, help="how many UTC days, ending today")
    parser.add_argument(
        "--provider", choices=(*keys.PROVIDERS, "all"), default="all", help="default: all"
    )
    parser.add_argument(
        "--threshold-pct",
        default=str(DEFAULT_THRESHOLD_PCT),
        help=f"flag differences over this %% (default {DEFAULT_THRESHOLD_PCT})",
    )
    parser.add_argument(
        "--threshold-usd",
        default=str(DEFAULT_THRESHOLD_USD),
        help=f"...and over this many dollars (default {DEFAULT_THRESHOLD_USD})",
    )
    parser.add_argument("--all-rows", action="store_true", help="list every model row")

    sub = parser.add_subparsers(dest="command")
    show = sub.add_parser("show", help="print the last saved check (no fetching)")
    show.add_argument("--provider", choices=(*keys.PROVIDERS, "all"), default="all")
    show.add_argument("--all-rows", action="store_true")
    for name, text in (
        ("set-key", "store a provider admin key in the OS Keychain"),
        ("delete-key", "remove a stored admin key"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("key_provider", choices=keys.PROVIDERS)
    return parser


def main(
    argv: list[str] | None = None,
    settings: Settings | None = None,
    http_client: httpx.Client | None = None,
) -> int:
    """Entry point. `settings` / `http_client` let tests use a temp DB and a fake network."""
    args = build_parser().parse_args(argv)
    if args.command == "set-key":
        return cmd_set_key(args)
    if args.command == "delete-key":
        return cmd_delete_key(args)
    try:
        Decimal(args.threshold_pct)
        Decimal(args.threshold_usd)
    except ArithmeticError:
        print("--threshold-pct and --threshold-usd must be numbers.")
        return 2
    settings = settings or get_settings()
    if args.command == "show":
        return cmd_show(args, settings)
    return cmd_run(args, settings, http_client)


if __name__ == "__main__":
    sys.exit(main())
