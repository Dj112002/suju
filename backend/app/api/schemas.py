"""Pydantic models for what the API receives and returns.

FastAPI uses them to (1) check incoming JSON and answer 422 with a clear message if it
is wrong, (2) shape the JSON it sends back (`response_model=...`): fields not listed
here are never sent, and (3) write the docs at http://127.0.0.1:8765/docs.

Times are UTC with a "Z"/offset. Money is US dollars (float).
Privacy: nothing here carries prompt or response text (it isn't stored anywhere).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints

from app.api.pet_settings import PetSettings, ResolvedColors
from app.budget.mood import Mood


def _as_utc(value: datetime) -> str:
    """Stored times are naive UTC; send them with an explicit UTC offset."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


UtcDatetime = Annotated[datetime, PlainSerializer(_as_utc, return_type=str)]
Provider = Literal["anthropic", "openai"]


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

Username = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=r"^\S+$")
]
Password = Annotated[str, StringConstraints(min_length=8, max_length=1024)]


class SetupIn(BaseModel):
    username: Username
    password: Password


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: Password


class ResetEmailIn(BaseModel):
    address: str = Field(min_length=3, max_length=254)
    app_password: str = Field(min_length=8, max_length=64)


class ResetEmailOut(BaseModel):
    configured: bool
    address: str | None = None  # the app password is never sent back


class LoginIn(BaseModel):
    username: str = Field(max_length=50)
    password: str = Field(max_length=1024)


class AuthOut(BaseModel):
    username: str
    # Send this back in the X-CSRF-Token header on every POST/PUT/DELETE.
    csrf_token: str


class AuthStatusOut(BaseModel):
    has_account: bool
    logged_in: bool
    username: str | None = None
    csrf_token: str | None = None


# ---------------------------------------------------------------------------
# Mood and budget
# ---------------------------------------------------------------------------


class MoodOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    mood: Mood
    reason: str


class BurnRateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    last_1h_usd: float
    last_24h_usd: float
    last_7d_usd: float
    per_day_usd: float | None = Field(description="pace used for days_left ($ per day)")
    basis: Literal["24h", "7d"] | None


class PromptsLeftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    low: int
    likely: int
    high: int
    average_cost_usd: float
    sample_size: int


class ModelPromptsLeftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    model: str
    messages: int
    average_cost_usd: float
    prompts_left: int | None


class ProviderBudgetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: str
    credits_usd: float = Field(description="credits you typed (counted for $ left)")
    first_credit_on: date | None
    spent_usd: float = Field(description="spent since the day of your first credit")
    unpriced_messages: int = Field(description="usage we couldn't price (not in spent_usd)")
    usd_left: float | None = Field(description="None until you add a credit")
    fraction_left: float | None
    burn: BurnRateOut
    days_left: float | None
    prompts_left: PromptsLeftOut | None
    by_model: list[ModelPromptsLeftOut]


class BudgetOut(BaseModel):
    computed_at: UtcDatetime
    usd_left_total: float | None
    providers: list[ProviderBudgetOut]
    mood: MoodOut


# ---------------------------------------------------------------------------
# Summary (reuses app/reports.py's DaySummary for "today")
# ---------------------------------------------------------------------------


class TokenTotalsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    input: int
    output: int
    cache_write_5m: int
    cache_write_1h: int
    cache_read: int
    thinking: int = Field(description="already included in output")
    total: int


class ModelSpendOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    model: str
    messages: int
    cost_usd: float
    unpriced_messages: int
    tokens: TokenTotalsOut


class DaySummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    day: date
    timezone_name: str
    total_cost_usd: float
    messages: int
    by_model: list[ModelSpendOut]
    tokens: TokenTotalsOut
    cost_by_kind: dict[str, float]
    cache_read_savings: float
    cache_write_premium: float
    cache_net_savings: float
    unpriced_messages: int
    unpriced_models: list[str]


class DailySpendOut(BaseModel):
    day: date
    cost_usd: float


class SummaryOut(BaseModel):
    generated_at: UtcDatetime
    mood: MoodOut
    usd_left_total: float | None
    providers: list[ProviderBudgetOut]
    burn: BurnRateOut = Field(description="all providers together")
    today: DaySummaryOut
    spent_7d_usd: float = Field(description="last 7 local calendar days, today included")
    daily: list[DailySpendOut] = Field(description="last 14 local days, oldest first")


# ---------------------------------------------------------------------------
# Per-prompt events
# ---------------------------------------------------------------------------


class UsageEventOut(BaseModel):
    """One API call: numbers only, never text."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ts: UtcDatetime
    source: str
    provider: str
    model: str
    session_id: str | None
    project: str | None
    is_subagent: bool
    input_tokens: int
    output_tokens: int
    thinking_tokens: int
    cache_write_5m: int
    cache_write_1h: int
    cache_read: int
    web_search_requests: int
    speed: str | None
    inference_geo: str | None
    cost_usd: float | None
    cost_status: str
    price_version: str | None


class EventsPageOut(BaseModel):
    items: list[UsageEventOut]
    total: int
    page: int
    page_size: int
    pages: int


# ---------------------------------------------------------------------------
# Credits
# ---------------------------------------------------------------------------


class CreditIn(BaseModel):
    """A credit entry: the credits you added, plus an optional amount paid (info only)."""

    provider: Provider
    amount_usd: float = Field(gt=0, le=1_000_000, description="credits you typed")
    paid_total_usd: float | None = Field(
        None, gt=0, le=1_000_000, description="optional: amount paid"
    )
    added_on: date | None = Field(None, description="local date; default today")
    note: str | None = Field(None, max_length=255)


class BalanceIn(BaseModel):
    """ "My balance is $X": the number shown on the provider's billing page right now."""

    provider: Provider
    balance_usd: float = Field(ge=0, le=1_000_000)


class CreditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider: str
    amount_usd: float
    paid_total_usd: float | None
    added_on: date
    note: str | None
    created_at: UtcDatetime


# ---------------------------------------------------------------------------
# Pet settings
# ---------------------------------------------------------------------------


class PetSettingsOut(PetSettings):
    colors: ResolvedColors = Field(description="ready-to-use ARGB colours for SuJu")


class BalanceOut(BaseModel):
    adjustment: CreditOut | None  # the entry that was added (None: already matched)
    usd_left: float
