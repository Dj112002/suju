import yaml

from app.cli import main
from tests.conftest import PRICES_FILE


def test_import_then_today(settings, capsys):
    assert main(["import"], settings) == 0
    out = capsys.readouterr().out
    assert "5 new message(s)" in out

    assert main(["today", "--date", "2026-12-12"], settings) == 0
    out = capsys.readouterr().out
    assert "claude-opus-5-5" in out
    assert "Total" in out
    assert "$0.0379" in out  # 0.01004 + 0.02702 + 0.00085
    assert "could not be priced" in out and "claude-imaginary-9" in out
    assert "SYNTHETIC" not in out  # never print prompt/response text


def test_reprice_after_adding_model(settings, tmp_path, capsys):
    main(["import"], settings)

    # Add the unknown model to a copy of the price file, then re-price.
    raw = yaml.safe_load(PRICES_FILE.read_text())
    models = raw["versions"][0]["providers"]["anthropic"]["models"]
    models["claude-imaginary-9"] = dict(models["claude-opus-5-5"], name="Imaginary")
    new_prices = tmp_path / "prices.yaml"
    new_prices.write_text(yaml.safe_dump(raw))
    settings2 = settings.model_copy(update={"prices_file": new_prices})

    assert main(["reprice"], settings2) == 0
    assert "1 event(s) changed" in capsys.readouterr().out
    main(["today", "--date", "2026-12-12"], settings2)
    assert "could not be priced" not in capsys.readouterr().out


def test_refuses_db_inside_claude_folder(settings, tmp_path):
    bad = settings.model_copy(update={"db_path": settings.claude_projects_dir / "suju.db"})
    try:
        main(["today"], bad)
    except SystemExit as exc:
        assert "Refusing" in str(exc)
    else:
        raise AssertionError("expected SystemExit")
    assert not (settings.claude_projects_dir / "suju.db").exists()
