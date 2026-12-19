from datetime import date

import pytest
import yaml
from pydantic import ValidationError

from app.cost.prices import PriceBook, PriceFile, load_price_book, normalize_model_id
from tests.conftest import PRICES_FILE


def test_real_price_file_loads_and_has_source(book):
    latest = book.latest
    assert latest.source_url.startswith("https://platform.claude.com/")
    assert latest.checked_on == date(2026, 12, 12)
    assert "anthropic" in latest.providers


def test_opus_5_5_prices(book):
    found = book.lookup("anthropic", "claude-opus-5-5", date(2026, 12, 12))
    assert found is not None
    p = found.price
    assert (p.input, p.output, p.cache_write_5m, p.cache_write_1h, p.cache_read) == (
        4.0,
        20.0,
        5.0,
        8.0,
        0.20,
    )
    assert found.version == "anthropic-2026-12-12"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("claude-opus-4-5-20251101", "claude-opus-4-5"),
        ("claude-opus-4-5@20251101", "claude-opus-4-5"),
        ("us.anthropic.claude-opus-5-5", "claude-opus-5-5"),
        ("anthropic.claude-haiku-4-5-20251001-v1:0", "claude-haiku-4-5"),
        ("claude-opus-5-5[1m]", "claude-opus-5-5"),
        ("  Claude-Sonnet-5-5 ", "claude-sonnet-5-5"),
        ("claude-opus-4-20250514", "claude-opus-4"),
    ],
)
def test_normalize_model_id(raw, expected):
    assert normalize_model_id(raw) == expected


def test_dated_id_finds_base_model(book):
    found = book.lookup("anthropic", "claude-haiku-4-5-20251001", date(2026, 12, 12))
    assert found is not None and found.model_key == "claude-haiku-4-5"


def test_unknown_model_returns_none(book):
    assert book.lookup("anthropic", "claude-imaginary-9", date(2026, 12, 12)) is None


def test_openai_block_is_filled_in(book):
    # Phase 5 replaced the placeholder with prices from OpenAI's own page
    # (more OpenAI checks live in tests/test_proxy_prices.py).
    openai = book.latest.providers["openai"]
    assert openai.placeholder is False
    assert openai.source_url == "https://developers.openai.com/api/docs/pricing"
    assert openai.models
    assert book.lookup("openai", "gpt-anything", date(2026, 12, 12)) is None


def _raw():
    with open(PRICES_FILE, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_rejects_wrong_cache_multiplier():
    raw = _raw()
    raw["versions"][0]["providers"]["anthropic"]["models"]["claude-opus-5-5"]["cache_write_1h"] = 1
    with pytest.raises(ValidationError):
        PriceFile.model_validate(raw)


def test_rejects_negative_price():
    raw = _raw()
    raw["versions"][0]["providers"]["anthropic"]["models"]["claude-opus-5-5"]["output"] = -1
    with pytest.raises(ValidationError):
        PriceFile.model_validate(raw)


def test_rejects_typo_field():
    raw = _raw()
    raw["versions"][0]["providers"]["anthropic"]["models"]["claude-opus-5-5"]["ouput"] = 20
    with pytest.raises(ValidationError):
        PriceFile.model_validate(raw)


def test_version_chosen_by_event_date():
    raw = _raw()
    newer = yaml.safe_load(yaml.safe_dump(raw["versions"][0]))
    newer["version"] = "anthropic-2027-01-01"
    newer["effective_from"] = date(2027, 1, 1)
    opus = newer["providers"]["anthropic"]["models"]["claude-opus-5-5"]
    opus.update(input=8.0, cache_write_5m=10.0, cache_write_1h=16.0)
    raw["versions"].append(newer)
    book = PriceBook(PriceFile.model_validate(raw))

    old = book.lookup("anthropic", "claude-opus-5-5", date(2026, 12, 31))
    new = book.lookup("anthropic", "claude-opus-5-5", date(2027, 1, 2))
    assert old.version == "anthropic-2026-12-12" and old.price.input == 4.0
    assert new.version == "anthropic-2027-01-01" and new.price.input == 8.0
    # A stored event can always be explained with its own version.
    assert book.get("anthropic", "claude-opus-5-5", "anthropic-2026-12-12").price.input == 4.0


def test_load_price_book_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_price_book(tmp_path / "nope.yaml")
