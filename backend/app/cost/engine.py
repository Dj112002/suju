"""Cost engine: tokens x price -> US dollars (Architecture.md section 3.2).

    cost = input_tokens    x price_in
         + output_tokens   x price_out        (thinking tokens are already inside output)
         + cache_write_5m  x price_cache_write_5m   (= 1.25 x input)
         + cache_write_1h  x price_cache_write_1h   (= 2.0  x input)
         + cache_read      x price_cache_read
         + web searches    x $10 / 1,000

Then, if they apply:
  * long-context tier (Claude Haiku 5.5, prompt > 100k tokens) swaps in the higher prices
  * fast mode multiplies every token price (fast input price / normal input price)
  * inference_geo "us" multiplies every token price by 1.1 (Claude 4.6 and later)

Everything here is plain Python with no database code, so the FastAPI app (Phase 2),
the proxy (Phase 5) and the estimator (Phase 6) can all reuse it.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.cost.prices import FoundPrice, TokenPrices

PER_MILLION = 1_000_000


class PricingError(Exception):
    """The event can't be priced honestly (e.g. fast mode on a model with no fast price)."""


@dataclass(frozen=True)
class TokenUsage:
    """Usage numbers of ONE API response (one assistant message)."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    cache_read: int = 0
    web_search_requests: int = 0
    speed: str | None = None  # "standard" or "fast" (OpenAI via the proxy: also "flex")
    inference_geo: str | None = None  # "global", "us", "not_available", ...

    @property
    def prompt_tokens(self) -> int:
        """Everything the model read: used for the long-context price tier."""
        return self.input_tokens + self.cache_write_5m + self.cache_write_1h + self.cache_read


@dataclass(frozen=True)
class CostBreakdown:
    """Dollar cost of one message, split by kind of token."""

    input: float = 0.0
    output: float = 0.0
    cache_write_5m: float = 0.0
    cache_write_1h: float = 0.0
    cache_read: float = 0.0
    web_search: float = 0.0

    @property
    def total(self) -> float:
        return (
            self.input
            + self.output
            + self.cache_write_5m
            + self.cache_write_1h
            + self.cache_read
            + self.web_search
        )


def _base_prices(usage: TokenUsage, found: FoundPrice) -> TokenPrices:
    """Pick normal or long-context prices for this request."""
    tier = found.price.long_context
    if tier is not None and usage.prompt_tokens > tier.threshold_tokens:
        return tier
    return found.price


def _multiplier(usage: TokenUsage, found: FoundPrice) -> float:
    """Combined multiplier for fast mode and US-only inference."""
    price = found.price
    mult = 1.0
    if usage.speed == "fast":
        if price.fast is None:
            raise PricingError(f"no fast-mode price for {found.model_key}")
        mult *= price.fast.input / price.input
    elif usage.speed == "flex":  # OpenAI Flex processing (cheaper, slower)
        if price.flex is None:
            raise PricingError(f"no flex price for {found.model_key}")
        mult *= price.flex.input / price.input
    elif usage.speed not in (None, "standard"):
        # A tier we have no price for (e.g. OpenAI "ultrafast" or "scale"): flag it
        # instead of silently charging the standard price.
        raise PricingError(f"no price for speed/tier {usage.speed!r}")
    if usage.inference_geo == "us":
        mult *= price.us_geo_multiplier
    return mult


def compute_cost(usage: TokenUsage, found: FoundPrice) -> CostBreakdown:
    """Return the dollar cost of one message. Raises PricingError if it can't be priced."""
    p = _base_prices(usage, found)
    m = _multiplier(usage, found) / PER_MILLION
    return CostBreakdown(
        input=usage.input_tokens * p.input * m,
        output=usage.output_tokens * p.output * m,
        cache_write_5m=usage.cache_write_5m * p.cache_write_5m * m,
        cache_write_1h=usage.cache_write_1h * p.cache_write_1h * m,
        cache_read=usage.cache_read * p.cache_read * m,
        web_search=usage.web_search_requests * found.web_search_per_1000 / 1000,
    )


@dataclass(frozen=True)
class CacheSavings:
    """What prompt caching did to the bill, compared with sending everything as input.

    read_savings   money saved because cached tokens were read cheaply
    write_premium  extra money paid to write the cache (writes cost more than input)
    net            read_savings - write_premium (positive = caching saved you money)
    """

    read_savings: float = 0.0
    write_premium: float = 0.0

    @property
    def net(self) -> float:
        return self.read_savings - self.write_premium


def cache_savings(usage: TokenUsage, found: FoundPrice) -> CacheSavings:
    """Compare the real cost with "no caching at all" for one message."""
    try:
        p = _base_prices(usage, found)
        m = _multiplier(usage, found) / PER_MILLION
    except PricingError:
        return CacheSavings()
    read_savings = usage.cache_read * (p.input - p.cache_read) * m
    write_premium = (
        usage.cache_write_5m * (p.cache_write_5m - p.input)
        + usage.cache_write_1h * (p.cache_write_1h - p.input)
    ) * m
    return CacheSavings(read_savings=read_savings, write_premium=write_premium)
