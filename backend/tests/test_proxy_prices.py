"""OpenAI prices (filled in for Phase 5) and the small cost-engine extensions they need."""

from __future__ import annotations

from datetime import date

import pytest
import yaml
from pydantic import ValidationError

from app.cost.engine import PricingError, TokenUsage, compute_cost
from app.cost.prices import PriceFile, normalize_model_id
from tests.conftest import PRICES_FILE

DAY = date(2026, 12, 12)


def openai(book, model):
    found = book.lookup("openai", model, DAY)
    assert found is not None, model
    return found


def test_openai_block_source_and_date(book):
    prov = book.latest.providers["openai"]
    assert prov.source_url == "https://developers.openai.com/api/docs/pricing"
    assert prov.checked_on == DAY
    assert prov.web_search_per_1000 == 10.0


def test_openai_spot_prices(book):
    # Values from https://developers.openai.com/api/docs/pricing on 2026-12-12.
    p = openai(book, "gpt-6.3-astra").price
    assert (p.input, p.output, p.cache_read, p.cache_write_5m, p.cache_write_1h) == (
        8.0,
        40.0,
        0.40,
        10.0,
        20.0,
    )
    assert (p.fast.input, p.fast.output) == (16.0, 80.0)
    assert p.flex is None  # GPT-6.3 Astra doesn't support Flex
    assert p.long_context.threshold_tokens == 272000
    assert (p.long_context.input, p.long_context.output) == (16.0, 60.0)

    mini = openai(book, "gpt-4o-mini").price
    assert (mini.input, mini.output, mini.cache_read) == (0.15, 0.60, 0.075)
    # Older models have no cache-write charge: a write costs the normal input price.
    assert mini.cache_write_5m == mini.cache_write_1h == mini.input


def test_openai_snapshot_ids_find_their_model(book):
    assert openai(book, "gpt-4o-2024-08-06").model_key == "gpt-4o"
    assert normalize_model_id("gpt-5.4-pro-2026-03-05") == "gpt-5.4-pro"
    # Anthropic ids are unchanged by the new rule.
    assert normalize_model_id("claude-opus-4-5-20251101") == "claude-opus-4-5"


def test_openai_cost_with_both_cache_write_lifetimes(book):
    # The worked example from OpenAI's prompt caching guide, at gpt-6.1-terra prices
    # ($1 input, $0.05 cached, 30m write 1.25x, 12h write 2.5x):
    usage = TokenUsage(input_tokens=1000, cache_read=4000, cache_write_5m=3000, cache_write_1h=4000)
    cost = compute_cost(usage, openai(book, "gpt-6.1-terra"))
    assert cost.total == pytest.approx((1000 * 1 + 4000 * 0.05 + 3000 * 1.25 + 4000 * 2.5) / 1e6)


def test_openai_long_context_tier(book):
    found = openai(book, "gpt-5.4")
    short = TokenUsage(input_tokens=272_000, output_tokens=1_000_000)
    long = TokenUsage(input_tokens=272_001, output_tokens=1_000_000)
    assert compute_cost(short, found).output == pytest.approx(15.0)
    assert compute_cost(long, found).output == pytest.approx(22.5)


def test_flex_and_unknown_tiers(book):
    found = openai(book, "gpt-5.4-mini")
    usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000, speed="flex")
    assert compute_cost(usage, found).total == pytest.approx(0.375 + 2.25)
    with pytest.raises(PricingError):  # no flex price for gpt-4o
        compute_cost(TokenUsage(input_tokens=1, speed="flex"), openai(book, "gpt-4o"))
    with pytest.raises(PricingError):  # a tier we don't know is flagged, not under-priced
        compute_cost(TokenUsage(input_tokens=1, speed="ultrafast"), found)
    # "standard" and missing speed still mean the normal price (Phase 1 behaviour).
    for speed in ("standard", None):
        assert compute_cost(TokenUsage(input_tokens=1_000_000, speed=speed), found).total == 0.75


def _raw():
    with open(PRICES_FILE, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_validator_checks_openai_cache_write_multipliers():
    raw = _raw()
    astra = raw["versions"][0]["providers"]["openai"]["models"]["gpt-6.3-astra"]
    astra["cache_write_1h"] = 16.0  # 2 x input would be right for Anthropic, not OpenAI
    with pytest.raises(ValidationError):
        PriceFile.model_validate(raw)


def test_validator_default_rule_is_still_anthropic():
    raw = _raw()
    astra = raw["versions"][0]["providers"]["openai"]["models"]["gpt-6.3-astra"]
    del astra["cache_write_rule"]  # falls back to Anthropic's 1.25x / 2x -> 12h price wrong
    with pytest.raises(ValidationError):
        PriceFile.model_validate(raw)


def test_validator_rejects_unknown_rule():
    raw = _raw()
    raw["versions"][0]["providers"]["openai"]["models"]["gpt-4o"]["cache_write_rule"] = "magic"
    with pytest.raises(ValidationError):
        PriceFile.model_validate(raw)
