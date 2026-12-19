"""`python -m app.estimator` (called in-process with a temporary database)."""

import pytest
from sqlalchemy import select

from app.config import Settings
from app.db.session import make_engine, make_session_factory
from app.estimator.__main__ import main, read_input
from app.estimator.store import EstimateRecord
from tests.conftest import PRICES_FILE


@pytest.fixture
def cli_settings(tmp_path):
    return Settings(
        db_path=tmp_path / "suju.db",
        claude_projects_dir=tmp_path / "projects",
        prices_file=PRICES_FILE,
    )


def saved_rows(settings):
    with make_session_factory(make_engine(settings.db_path))() as db:
        return db.scalars(select(EstimateRecord)).all()


def test_estimate_plan_file_and_save(cli_settings, tmp_path, capsys):
    plan = tmp_path / "plan.md"
    plan.write_text("# My plan\n## Phase 1\n- a\n- b\n## Phase 2\n- c\n", encoding="utf-8")
    code = main([str(plan)], settings=cli_settings)
    assert code == 0
    out = capsys.readouterr().out
    assert "Building this plan" in out and "in credits" in out
    assert "card" not in out.lower() and "tax" not in out.lower()  # credits only
    assert "Saved as estimate #1" in out
    rows = saved_rows(cli_settings)
    assert [(r.idea_title, r.full_text) for r in rows] == [("My plan", None)]


def test_estimate_idea_no_save_brief(cli_settings, capsys):
    code = main(["Add CSV export", "--no-save", "--brief"], settings=cli_settings)
    assert code == 0
    out = capsys.readouterr().out
    assert "This idea" in out and "How this was worked out" not in out
    assert not cli_settings.db_path.exists()


def test_store_text_opt_in(cli_settings, capsys):
    assert main(["Add CSV export", "--store-text"], settings=cli_settings) == 0
    assert saved_rows(cli_settings)[0].full_text == "Add CSV export"


def test_errors_and_help(cli_settings, capsys):
    assert main([], settings=cli_settings) == 2
    with pytest.raises(SystemExit):  # the card-limit helper is gone
        main(["--limit", "5000"], settings=cli_settings)
    assert main(["x", "--model", "nope", "--no-save"], settings=cli_settings) == 1
    assert "Error" in capsys.readouterr().err


def test_read_input(tmp_path):
    f = tmp_path / "idea.txt"
    f.write_text("hello", encoding="utf-8")
    assert read_input(str(f)) == ("hello", "idea.txt")
    assert read_input("just an idea") == ("just an idea", None)
    assert read_input("x" * 5000)[1] is None  # too long to be a file name
