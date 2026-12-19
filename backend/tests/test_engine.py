from datetime import date

import pytest

from app.cost.engine import PricingError, TokenUsage, cache_savings, compute_cost

DAY = date(2026, 12, 12)


def price(book, model):
    found = book.lookup("anthropic", model, DAY)
    assert found is not None
    return found


def test_basic_cost_all_token_kinds(book):
    # Opus 5.5: in $4, out $20, write5m $5, write1h $8, read $0.20 per MTok
    usage = TokenUsage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_write_5m=1_000_000,
        cache_write_1h=1_000_000,
        cache_read=1_000_000,
    )
    c = compute_cost(usage, price(book, "claude-opus-5-5"))
    assert c.input == pytest.approx(4.0)
    assert c.output == pytest.approx(20.0)
    assert c.cache_write_5m == pytest.approx(5.0)
    assert c.cache_write_1h == pytest.approx(8.0)
    assert c.cache_read == pytest.approx(0.20)
    assert c.total == pytest.approx(37.20)


def test_small_message(book):
    usage = TokenUsage(input_tokens=10, output_tokens=200, cache_write_5m=1000, cache_read=5000)
    assert compute_cost(usage, price(book, "claude-opus-5-5")).total == pytest.approx(0.01004)


def test_fast_mode_scales_all_token_prices(book):
    usage = TokenUsage(
        input_tokens=1_000_000, output_tokens=1_000_000, cache_read=1_000_000, speed="fast"
    )
    c = compute_cost(usage, price(book, "claude-opus-5-5"))
    assert c.input == pytest.approx(8.0)  # fast price from the pricing page
    assert c.output == pytest.approx(40.0)
    assert c.cache_read == pytest.approx(0.40)  # cache multiplier stacks on fast


def test_fast_mode_without_fast_price_is_an_error(book):
    with pytest.raises(PricingError):
        compute_cost(TokenUsage(output_tokens=10, speed="fast"), price(book, "claude-haiku-4-5"))


def test_us_inference_geo_multiplier(book):
    usage = TokenUsage(input_tokens=1_000_000, inference_geo="us")
    assert compute_cost(usage, price(book, "claude-opus-5-5")).total == pytest.approx(4.4)
    # Older models have no geo option: no multiplier.
    assert compute_cost(usage, price(book, "claude-opus-4-5")).total == pytest.approx(5.0)


def test_haiku_5_5_long_context_tier(book):
    haiku = price(book, "claude-haiku-5-5")
    short = TokenUsage(input_tokens=100_000, output_tokens=1_000_000)
    long_ = TokenUsage(input_tokens=60_000, cache_read=40_001, output_tokens=1_000_000)
    assert compute_cost(short, haiku).output == pytest.approx(0.50)
    assert compute_cost(long_, haiku).output == pytest.approx(2.50)


def test_web_search_charge(book):
    usage = TokenUsage(web_search_requests=3)
    assert compute_cost(usage, price(book, "claude-opus-5-5")).web_search == pytest.approx(0.03)


def test_cache_savings(book):
    # 1M cache read on Opus 5.5 saves $4.00 - $0.20; 1M 5m write costs $1 extra.
    usage = TokenUsage(cache_read=1_000_000, cache_write_5m=1_000_000)
    s = cache_savings(usage, price(book, "claude-opus-5-5"))
    assert s.read_savings == pytest.approx(3.80)
    assert s.write_premium == pytest.approx(1.00)
    assert s.net == pytest.approx(2.80)
