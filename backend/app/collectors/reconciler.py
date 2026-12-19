"""Fetch the providers' OFFICIAL usage and cost numbers (Phase 7, the "Reconciler" collector).

These numbers lag by hours, so they are only used to CHECK SuJu's own numbers
(app/reconcile/service.py), never as the live source.

Endpoints (checked against the official docs on 2026-12-12):

Anthropic - Usage and Cost Analytics API (beta)
    https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api
    GET https://api.anthropic.com/v1/organizations/analytics/cost    (USD, in cents)
    GET https://api.anthropic.com/v1/organizations/analytics/usage   (tokens, requests)
    headers: x-api-key: <Admin API key>, anthropic-version, anthropic-beta
    params:  starting_at / ending_at (RFC 3339, max 31 days per request),
             time_bucket_width=1d, group_by[]=model, order_by=time, order=asc,
             limit (rows, max 1000), page=<next_page> while has_more
    Data lands within ~4 h, up to 24 h; `data_refreshed_at` says where complete data ends.
    HTTP 410 = the page cursor expired because the data refreshed -> start again.

OpenAI - Usage API and Costs API
    https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage
    GET https://api.openai.com/v1/organization/costs              (USD, dollars)
    GET https://api.openai.com/v1/organization/usage/completions  (tokens, requests)
    header:  Authorization: Bearer <Admin key>
    params:  start_time / end_time (Unix seconds), bucket_width=1d,
             group_by=line_item (costs) / group_by=model (usage), limit (buckets),
             page=<next_page> while has_more

Everything is returned as plain `OfficialRow`s: one per (UTC day, model).
API keys only ever go into request headers; they are never logged or put in errors.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx

from app.cost.prices import normalize_model_id

ANTHROPIC_BASE_URL = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2026-10-21"
ANTHROPIC_ANALYTICS_BETA = "analytics-usage-cost-2026-08-24"
# The analytics API's earliest date and max range per request (docs, "Date ranges").
ANTHROPIC_EARLIEST_DAY = date(2026, 1, 1)
MAX_DAYS_PER_REQUEST = 31

OPENAI_BASE_URL = "https://api.openai.com"

# A generic client name (no personal details), as the Anthropic docs suggest for integrations.
USER_AGENT = "SuJu-cost-monitor/0.7 (local)"

# Rows without a model (Anthropic: code execution / agent sessions; OpenAI: other line items).
NO_MODEL = "(no model: tools / other)"


class ProviderError(Exception):
    """Fetching official numbers failed. The message is safe to show (no key inside)."""


@dataclass
class OfficialRow:
    """The provider's numbers for one UTC day and one model."""

    day: date
    model: str  # normalised the same way SuJu normalises its own model ids
    cost_usd: Decimal | None = None  # what you are billed (after discounts, before credits)
    list_cost_usd: Decimal | None = None  # at list prices (Anthropic only)
    tokens: int | None = None
    requests: int | None = None


@dataclass
class OfficialData:
    """Everything one provider returned for a range of days."""

    provider: str
    rows: dict[tuple[date, str], OfficialRow] = field(default_factory=dict)
    # Anthropic only: usage after this moment is missing or partial. None = unknown.
    data_refreshed_at: datetime | None = None
    # True once at least one cost response arrived (even with zero rows).
    has_cost_data: bool = False

    def row(self, day: date, model: str) -> OfficialRow:
        key = (day, model)
        if key not in self.rows:
            self.rows[key] = OfficialRow(day=day, model=model)
        return self.rows[key]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def day_start(day: date) -> datetime:
    """Midnight UTC at the start of `day` (timezone-aware)."""
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def rfc3339(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_rfc3339(text: str) -> datetime:
    """'2026-09-18T16:02:11Z' -> naive UTC datetime (how SuJu stores times)."""
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


def chunk_days(first: date, last: date, size: int = MAX_DAYS_PER_REQUEST) -> Iterator[tuple]:
    """Split [first, last] (inclusive) into pieces of at most `size` days."""
    start = first
    while start <= last:
        end = min(last, start + timedelta(days=size - 1))
        yield start, end
        start = end + timedelta(days=1)


def model_key(model: str | None) -> str:
    return normalize_model_id(model) if model else NO_MODEL


def _add(a: Decimal | None, b: Decimal) -> Decimal:
    return b if a is None else a + b


def _add_int(a: int | None, b: int) -> int:
    return b if a is None else a + b


class _Http:
    """GET with friendly errors and polite retries on 429 / 5xx."""

    def __init__(
        self,
        client: httpx.Client,
        provider: str,
        headers: dict[str, str],
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = 3,
    ):
        self.client = client
        self.provider = provider
        self.headers = headers
        self.sleep = sleep
        self.max_retries = max_retries

    def get(self, url: str, params: list[tuple[str, str]]) -> httpx.Response:
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.client.get(url, params=params, headers=self.headers)
            except httpx.HTTPError as exc:
                # str(exc) can contain the URL but never our headers, so it's safe to show.
                raise ProviderError(
                    f"Could not reach {self.provider}'s API ({type(exc).__name__}). "
                    "Check your internet connection and try again."
                ) from None
            retryable = resp.status_code == 429 or resp.status_code >= 500
            if retryable and attempt < self.max_retries:
                self.sleep(_retry_after(resp, attempt))
                continue
            return resp
        raise AssertionError("unreachable")  # pragma: no cover

    def check(self, resp: httpx.Response) -> dict[str, Any]:
        """Turn an HTTP error into a ProviderError with a plain-words message."""
        code = resp.status_code
        if code in (401, 403):
            raise ProviderError(
                f"{self.provider} rejected the stored key (HTTP {code}). The usage and cost "
                "endpoints need an ADMIN key from an organization, not a normal API key. "
                f"Replace it with: .venv/bin/python -m app.reconcile set-key {self.provider}"
            )
        if code == 429:
            raise ProviderError(
                f"{self.provider} is rate-limiting us (HTTP 429). Wait a minute and try again."
            )
        if code >= 400:
            raise ProviderError(f"{self.provider} returned HTTP {code}: {_error_message(resp)}")
        try:
            return resp.json()
        except ValueError:
            raise ProviderError(f"{self.provider} returned something that isn't JSON.") from None


def _retry_after(resp: httpx.Response, attempt: int) -> float:
    try:
        return min(60.0, float(resp.headers.get("retry-after", "")))
    except ValueError:
        return float(2**attempt)  # 1 s, 2 s, 4 s ...


def _error_message(resp: httpx.Response) -> str:
    """The provider's own error text (both APIs use {"error": {"message": ...}})."""
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200] or resp.reason_phrase
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict) and err.get("message"):
        return str(err["message"])[:300]
    return str(body)[:200]


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------


class AnthropicReconcileClient:
    """Reads Anthropic's Usage and Cost Analytics API with an Admin API key."""

    provider = "anthropic"

    def __init__(
        self,
        admin_key: str,
        client: httpx.Client | None = None,
        base_url: str = ANTHROPIC_BASE_URL,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=30.0)
        self._http = _Http(
            self._client,
            self.provider,
            {
                "x-api-key": admin_key,
                "anthropic-version": ANTHROPIC_VERSION,
                "anthropic-beta": ANTHROPIC_ANALYTICS_BETA,
                "user-agent": USER_AGENT,
            },
            sleep=sleep,
        )

    def _rows(self, endpoint: str, first: date, last: date) -> Iterator[tuple[dict, Any]]:
        """Yield (row, data_refreshed_at) for every row of every page, one chunk at a time."""
        url = f"{self.base_url}/v1/organizations/analytics/{endpoint}"
        for start, end in chunk_days(first, last):
            base = [
                ("starting_at", rfc3339(day_start(start))),
                ("ending_at", rfc3339(day_start(end + timedelta(days=1)))),
                ("time_bucket_width", "1d"),
                ("group_by[]", "model"),
                ("order_by", "time"),
                ("order", "asc"),
                ("limit", "1000"),
            ]
            yield from self._paged(url, base)

    def _paged(self, url: str, base: list[tuple[str, str]]) -> Iterator[tuple[dict, Any]]:
        # A 410 means the cursor expired because the data refreshed: restart this chunk
        # once from the first page (rows already read are thrown away, not double counted).
        for _restart in range(2):
            rows: list[tuple[dict, Any]] = []
            page: str | None = None
            expired = False
            while True:
                params = base + ([("page", page)] if page else [])
                resp = self._http.get(url, params)
                if resp.status_code == 410:
                    expired = True
                    break
                body = self._http.check(resp)
                refreshed = body.get("data_refreshed_at")
                for row in body.get("data") or []:
                    rows.append((row, refreshed))
                if not rows:  # empty range: still report the refresh time
                    rows.append(({}, refreshed))
                if not body.get("has_more"):
                    break
                page = body.get("next_page")
                if not page:
                    break
            if not expired:
                yield from rows
                return
        raise ProviderError("anthropic's data kept refreshing while we paged. Try again.")

    def fetch(self, first: date, last: date) -> OfficialData:
        """Daily cost and tokens per model for UTC days first..last (inclusive)."""
        if first < ANTHROPIC_EARLIEST_DAY:
            first = ANTHROPIC_EARLIEST_DAY  # the analytics API has no data before 2026
        data = OfficialData(provider=self.provider)
        if first > last:
            return data
        refreshed_seen: list[datetime] = []

        def note_refresh(value: Any) -> None:
            if value:
                refreshed_seen.append(parse_rfc3339(value))

        for row, refreshed in self._rows("cost", first, last):
            data.has_cost_data = True
            note_refresh(refreshed)
            if not row:
                continue
            cost = row.get("cost") or {}
            day = parse_rfc3339(row["starting_at"]).date()
            out = data.row(day, model_key((row.get("group") or {}).get("model")))
            # Amounts are decimal strings in CENTS: "41280.000000" = $412.80.
            if cost.get("amount") is not None:
                out.cost_usd = _add(out.cost_usd, Decimal(cost["amount"]) / 100)
            if cost.get("list_amount") is not None:
                out.list_cost_usd = _add(out.list_cost_usd, Decimal(cost["list_amount"]) / 100)

        for row, refreshed in self._rows("usage", first, last):
            note_refresh(refreshed)
            if not row:
                continue
            usage = row.get("usage") or {}
            day = parse_rfc3339(row["starting_at"]).date()
            out = data.row(day, model_key((row.get("group") or {}).get("model")))
            out.tokens = _add_int(out.tokens, _anthropic_total_tokens(usage))
            if usage.get("requests") is not None:
                out.requests = _add_int(out.requests, int(usage["requests"]))

        # With several requests, trust only the EARLIEST refresh time we were told.
        data.data_refreshed_at = min(refreshed_seen) if refreshed_seen else None
        return data


def _anthropic_total_tokens(usage: dict) -> int:
    if usage.get("total_tokens") is not None:
        return int(usage["total_tokens"])
    cache = usage.get("cache_creation") or {}
    return int(
        (usage.get("uncached_input_tokens") or 0)
        + (cache.get("ephemeral_5m_input_tokens") or 0)
        + (cache.get("ephemeral_1h_input_tokens") or 0)
        + (usage.get("cache_read_input_tokens") or 0)
        + (usage.get("output_tokens") or 0)
    )


# ---------------------------------------------------------------------------
# OpenAI
# ---------------------------------------------------------------------------


class OpenAIReconcileClient:
    """Reads OpenAI's organization Costs and Usage APIs with an Admin key."""

    provider = "openai"

    def __init__(
        self,
        admin_key: str,
        client: httpx.Client | None = None,
        base_url: str = OPENAI_BASE_URL,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=30.0)
        self._http = _Http(
            self._client,
            self.provider,
            {"authorization": f"Bearer {admin_key}", "user-agent": USER_AGENT},
            sleep=sleep,
        )

    def _buckets(self, path: str, group_by: str, first: date, last: date) -> Iterator[dict]:
        """Yield every daily bucket of every page."""
        url = f"{self.base_url}{path}"
        for start, end in chunk_days(first, last):
            n_days = (end - start).days + 1
            base = [
                ("start_time", str(int(day_start(start).timestamp()))),
                ("end_time", str(int(day_start(end + timedelta(days=1)).timestamp()))),
                ("bucket_width", "1d"),
                ("group_by", group_by),
                ("limit", str(n_days)),  # limit counts buckets (days); max 31 for usage
            ]
            page: str | None = None
            while True:
                params = base + ([("page", page)] if page else [])
                body = self._http.check(self._http.get(url, params))
                yield from body.get("data") or []
                if not body.get("has_more") or not body.get("next_page"):
                    break
                page = body["next_page"]

    def fetch(self, first: date, last: date) -> OfficialData:
        data = OfficialData(provider=self.provider)
        for bucket in self._buckets("/v1/organization/costs", "line_item", first, last):
            data.has_cost_data = True
            day = datetime.fromtimestamp(int(bucket["start_time"]), UTC).date()
            for result in bucket.get("results") or []:
                amount = (result.get("amount") or {}).get("value")
                if amount is None:
                    continue
                model = result.get("model") or _model_from_line_item(result.get("line_item"))
                out = data.row(day, model_key(model))
                # `value` is a JSON number in DOLLARS; str() first so Decimal stays exact.
                out.cost_usd = _add(out.cost_usd, Decimal(str(amount)))

        for bucket in self._buckets("/v1/organization/usage/completions", "model", first, last):
            day = datetime.fromtimestamp(int(bucket["start_time"]), UTC).date()
            for result in bucket.get("results") or []:
                out = data.row(day, model_key(result.get("model")))
                tokens = int(result.get("input_tokens") or 0) + int(
                    result.get("output_tokens") or 0
                )
                out.tokens = _add_int(out.tokens, tokens)
                if result.get("num_model_requests") is not None:
                    out.requests = _add_int(out.requests, int(result["num_model_requests"]))
        return data


def _model_from_line_item(line_item: str | None) -> str | None:
    """'gpt-6.3-astra, input_tokens' -> 'gpt-6.3-astra'."""
    if not line_item:
        return None
    return line_item.split(",", 1)[0].strip() or None


def make_client(provider: str, admin_key: str, **kwargs: Any):
    """The right reconcile client for a provider name."""
    if provider == "anthropic":
        return AnthropicReconcileClient(admin_key, **kwargs)
    if provider == "openai":
        return OpenAIReconcileClient(admin_key, **kwargs)
    raise ValueError(f"unknown provider {provider!r}")
