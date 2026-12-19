"""Load and validate the versioned price file (config/prices.yaml).

Main entry points:
    book = load_price_book(path)                      # read + validate the YAML
    found = book.lookup("anthropic", model, when)     # price for an event
    price = book.get("anthropic", model, version)     # price of a stored event's version

The file is validated with pydantic on load (Architecture.md section 7: "Tampered price
file"): negative numbers, unknown fields, or cache prices that do not match Anthropic's
published multipliers (5m write = 1.25 x input, 1h write = 2 x input) are rejected.

OpenAI (Phase 5) reuses the same five columns: `cache_write_5m` holds OpenAI's 30-minute
cache-write price and `cache_write_1h` its 12-hour one. A model sets `cache_write_rule`
to say which multipliers to check (see _CACHE_WRITE_RULES below). Anthropic entries
don't set it, so they are checked exactly as before.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

# ---------------------------------------------------------------------------
# Pydantic models that describe the YAML file
# ---------------------------------------------------------------------------


class _Strict(BaseModel):
    # Typos in the YAML (e.g. "ouput:") become errors instead of being ignored.
    model_config = ConfigDict(extra="forbid", frozen=True)


class FastPrice(_Strict):
    input: float = Field(gt=0)
    output: float = Field(gt=0)


# Cache-write price = input price x these multipliers (short-lived write, long-lived write).
#   anthropic   5-minute write 1.25 x, 1-hour write 2 x            (the default)
#   openai_ttl  OpenAI GPT-5.6 and later: 30-minute write 1.25 x, 12-hour write 2.5 x
#   none        no cache-write charge: written tokens cost the normal input price
#               (older OpenAI models; their usage never reports writes anyway)
_CACHE_WRITE_RULES: dict[str, tuple[float, float]] = {
    "anthropic": (1.25, 2.0),
    "openai_ttl": (1.25, 2.5),
    "none": (1.0, 1.0),
}


class TokenPrices(_Strict):
    """The five per-MTok prices for one model (or one long-context tier)."""

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_write_5m: float = Field(ge=0)
    cache_write_1h: float = Field(ge=0)
    cache_read: float = Field(ge=0)
    # Which cache-write multipliers apply (keys of _CACHE_WRITE_RULES).
    cache_write_rule: Literal["anthropic", "openai_ttl", "none"] = "anthropic"

    @model_validator(mode="after")
    def _check_cache_multipliers(self) -> TokenPrices:
        # Cache write prices are fixed multiples of the input price.
        # If these do not hold, the file was probably edited by mistake.
        def close(a: float, b: float) -> bool:
            return abs(a - b) <= 0.01 * max(b, 1e-9)

        short, long = _CACHE_WRITE_RULES[self.cache_write_rule]
        if not close(self.cache_write_5m, self.input * short):
            raise ValueError(f"cache_write_5m should be {short} x input")
        if not close(self.cache_write_1h, self.input * long):
            raise ValueError(f"cache_write_1h should be {long} x input")
        if self.cache_read > self.input:
            raise ValueError("cache_read should be cheaper than input")
        return self


class LongContextTier(TokenPrices):
    threshold_tokens: int = Field(gt=0)


class ModelPrice(TokenPrices):
    name: str
    fast: FastPrice | None = None
    # OpenAI Flex processing (service_tier "flex"): optional, like `fast`.
    flex: FastPrice | None = None
    us_geo_multiplier: float = Field(default=1.0, ge=1.0)
    long_context: LongContextTier | None = None
    aliases: list[str] = Field(default_factory=list)


class ProviderPrices(_Strict):
    placeholder: bool = False
    # Optional: where THIS provider's prices were copied from, when it differs from the
    # version's source_url / checked_on (e.g. OpenAI's own pricing page).
    source_url: str | None = None
    checked_on: date | None = None
    web_search_per_1000: float = Field(default=0.0, ge=0)
    models: dict[str, ModelPrice] = Field(default_factory=dict)


class PriceVersion(_Strict):
    version: str
    effective_from: date
    checked_on: date
    source_url: str
    providers: dict[str, ProviderPrices]


class PriceFile(_Strict):
    schema_: int = Field(alias="schema")
    versions: list[PriceVersion] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_versions(self) -> PriceFile:
        names = [v.version for v in self.versions]
        if len(names) != len(set(names)):
            raise ValueError("version names must be unique")
        return self


# ---------------------------------------------------------------------------
# Model id normalisation
# ---------------------------------------------------------------------------

_DATE_SUFFIX = re.compile(r"[-@]\d{8}$")  # claude-opus-4-5-20251101, claude-opus-4-5@20251101
_DASHED_DATE_SUFFIX = re.compile(r"-\d{4}-\d{2}-\d{2}$")  # OpenAI snapshots: gpt-4o-2024-08-06
_BEDROCK_VERSION = re.compile(r"-v\d+(:\d+)?$")  # anthropic.claude-...-v1:0
_BRACKET_SUFFIX = re.compile(r"\[[^\]]*\]$")  # claude-opus-5-5[1m]


def normalize_model_id(model: str) -> str:
    """Turn the many spellings of a model id into the plain id used in prices.yaml.

    Examples:
        "claude-opus-4-5-20251101"            -> "claude-opus-4-5"
        "us.anthropic.claude-opus-5-5"        -> "claude-opus-5-5"
        "anthropic.claude-haiku-4-5-20251001-v1:0" -> "claude-haiku-4-5"
        "claude-opus-5-5[1m]"                 -> "claude-opus-5-5"
        "gpt-4o-mini-2024-07-18"              -> "gpt-4o-mini"
    """
    m = model.strip().lower()
    m = _BRACKET_SUFFIX.sub("", m)
    if "anthropic." in m:  # Bedrock: "anthropic.", "us.anthropic.", "global.anthropic."
        m = m.split("anthropic.", 1)[1]
    m = _BEDROCK_VERSION.sub("", m)
    m = _DATE_SUFFIX.sub("", m)
    m = _DASHED_DATE_SUFFIX.sub("", m)
    return m


# ---------------------------------------------------------------------------
# The price book: what the rest of the app uses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FoundPrice:
    version: str
    model_key: str  # the key in prices.yaml, e.g. "claude-opus-5-5"
    price: ModelPrice
    web_search_per_1000: float


class PriceBook:
    """All price versions from the file, with helpers to find the right one."""

    def __init__(self, price_file: PriceFile):
        # Oldest first, so "newest version on or before a date" is easy to find.
        self.versions: list[PriceVersion] = sorted(
            price_file.versions, key=lambda v: v.effective_from
        )

    @property
    def latest(self) -> PriceVersion:
        return self.versions[-1]

    def _version_for(self, when: datetime | date) -> PriceVersion:
        day = when.date() if isinstance(when, datetime) else when
        chosen = self.versions[0]  # events older than every version use the oldest one
        for v in self.versions:
            if v.effective_from <= day:
                chosen = v
        return chosen

    @staticmethod
    def _find_in_version(v: PriceVersion, provider: str, model: str) -> FoundPrice | None:
        prov = v.providers.get(provider)
        if prov is None:
            return None
        wanted = normalize_model_id(model)
        for key, price in prov.models.items():
            names = {normalize_model_id(key), *(normalize_model_id(a) for a in price.aliases)}
            if wanted in names:
                return FoundPrice(v.version, key, price, prov.web_search_per_1000)
        return None

    def lookup(self, provider: str, model: str, when: datetime | date) -> FoundPrice | None:
        """Price to use for a NEW event at time `when`. None = unknown model."""
        return self._find_in_version(self._version_for(when), provider, model)

    def get(self, provider: str, model: str, version: str) -> FoundPrice | None:
        """Price from a specific version (to explain an already-stored event)."""
        for v in self.versions:
            if v.version == version:
                return self._find_in_version(v, provider, model)
        return None


def load_price_book(path: Path) -> PriceBook:
    """Read prices.yaml, validate it, and return a PriceBook.

    Raises FileNotFoundError or pydantic.ValidationError if the file is missing/invalid.
    """
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return PriceBook(PriceFile.model_validate(raw))
