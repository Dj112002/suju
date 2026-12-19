"""Estimator command line (Phase 6).

Run from the backend/ folder:
    .venv/bin/python -m app.estimator ../Architecture.md                # estimate a plan file
    .venv/bin/python -m app.estimator "Add a dark mode toggle"          # estimate an idea

Options:
    --provider anthropic     which provider's prices to use
    --model ID               compare this model (repeat for more; default Opus/Sonnet/Haiku 5.5)
    --credits-left 120       your $ left (default: worked out from the credits table)
    --title / --kind         set the title, or force "idea" / "plan"
    --no-save                don't store the estimate
    --store-text             ALSO store the full text (off by default, for privacy)
    --exact-tokens           count tokens with Anthropic's API (sends the text there;
                             needs the `anthropic` package and a key in the keychain)
    --brief                  hide the work-unit list and assumptions
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.cost.prices import load_price_book
from app.db.session import init_db, make_engine, make_session_factory
from app.estimator.service import estimate_text
from app.estimator.text import render_estimate


def parse_money(value: str) -> Decimal:
    try:
        return Decimal(value.replace("$", "").replace(",", "").strip())
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"not an amount: {value!r}") from exc


def read_input(arg: str) -> tuple[str, str | None]:
    """A path to an existing file -> (its text, file name); anything else is the idea text."""
    path = Path(arg).expanduser()
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8"), path.name
    except OSError:  # e.g. a long idea that isn't a valid file name
        pass
    return arg, None


def _open_session(settings: Settings, write: bool) -> Session:
    """Open the SuJu database. Without `write`, a missing database is never created."""
    if not write and not settings.db_path.exists():
        engine = make_engine(":memory:")  # nothing saved, no history: use an empty DB
        init_db(engine)
    else:
        engine = make_engine(settings.db_path)
        if write or not inspect(engine).has_table("usage_events"):
            init_db(engine)
    return make_session_factory(engine)()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m app.estimator",
        description="Estimate what an idea or plan will cost (in credits).",
    )
    p.add_argument("input", nargs="?", help="a plan file (e.g. ../Architecture.md) or idea text")
    p.add_argument("--provider", default="anthropic")
    p.add_argument("--model", action="append", dest="models", metavar="ID")
    p.add_argument("--credits-left", type=parse_money)
    p.add_argument("--title")
    p.add_argument("--kind", choices=["idea", "plan"])
    p.add_argument("--no-save", action="store_true")
    p.add_argument("--store-text", action="store_true")
    p.add_argument("--exact-tokens", action="store_true")
    p.add_argument("--brief", action="store_true")
    return p


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = settings or get_settings()
    if args.input is None:
        build_parser().print_help()
        return 2

    save = not args.no_save
    db = _open_session(settings, write=save)
    try:
        text, file_name = read_input(args.input)
        book = load_price_book(settings.prices_file)
        result = estimate_text(
            db,
            book,
            text,
            title=args.title or None,
            kind=args.kind,
            provider=args.provider,
            models=args.models,
            credits_left_usd=args.credits_left,
            save=save,
            store_full_text=args.store_text,
            exact_token_count=args.exact_tokens,
        )
        if file_name and not args.title:
            print(f"(read {file_name})")
        print(render_estimate(result, details=not args.brief))
        return 0
    except (ValueError, LookupError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
