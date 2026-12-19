"""Plain-words explanations for why SuJu's numbers and the provider's numbers differ.

Each function returns a short paragraph that the CLI prints and the dashboard can
show next to a flagged row. They only *suggest* likely causes; SuJu can't know for sure.
"""

from __future__ import annotations

from decimal import Decimal

TAX_NOTE = (
    "Note: neither number includes the tax the platform adds when you buy credits; "
    "the card charge on your receipt is higher than both."
)

INCOMPLETE = (
    "The provider's numbers for this day are probably not final yet (their data lags by "
    "up to a day), so this day is not checked. Run the check again tomorrow."
)


def suju_only(provider: str, unpriced: int) -> str:
    parts = [
        "SuJu recorded spend here, but the provider's billing shows none for this model and day.",
        _subscription_hint(provider),
        "Or the key that made these calls belongs to a different organization than your admin key.",
    ]
    if unpriced:
        parts.append(_unpriced_hint(unpriced))
    return " ".join(p for p in parts if p)


def provider_only(provider: str) -> str:
    return (
        "The provider billed usage that SuJu never saw. Likely causes: another computer or "
        "another API key (scripts, apps or teammates) that doesn't go through SuJu; "
        "use in the provider's web console/playground; batch jobs; or tools billed on their "
        "own (code execution, agent sessions)."
    )


def suju_higher(provider: str, discounted: bool, unpriced: int) -> str:
    parts = [
        "SuJu's number is HIGHER than the bill.",
        _subscription_hint(provider),
    ]
    if discounted:
        parts.append(
            "The provider gave a discount here (billed amount is below list price, e.g. "
            "batch or negotiated pricing), while SuJu uses list prices."
        )
    parts.append(
        "The price file (config/prices.yaml) may not match the price you were billed at; "
        "check it against the official pricing page."
    )
    if unpriced:
        parts.append(_unpriced_hint(unpriced))
    return " ".join(p for p in parts if p)


def suju_lower(provider: str, unpriced: int) -> str:
    parts = ["SuJu's number is LOWER than the bill."]
    if unpriced:
        parts.append(_unpriced_hint(unpriced))
    parts.append(
        "Likely causes: usage from another computer or API key that SuJu doesn't watch; "
        "premiums SuJu may not know about (long-context, fast mode, US-only inference); "
        "or the price file is older than the provider's current prices."
    )
    return " ".join(parts)


def _subscription_hint(provider: str) -> str:
    if provider != "anthropic":
        return ""
    return (
        "If you use Claude Code with a Claude subscription (Pro/Max) instead of an API key, "
        "that usage is paid by the subscription and never appears in the Console's costs, "
        "but SuJu still prices it from the local logs."
    )


def _unpriced_hint(unpriced: int) -> str:
    return (
        f"{unpriced} SuJu message(s) on this day have an unknown price (model missing from "
        "prices.yaml), so they are NOT in SuJu's total. Add the model and run "
        "`python -m app.cli reprice`."
    )


def for_row(
    provider: str,
    status: str,
    suju: Decimal,
    official: Decimal | None,
    list_official: Decimal | None,
    unpriced: int,
) -> str | None:
    """The explanation for one compared row (None when there is nothing to explain)."""
    if status == "incomplete":
        return INCOMPLETE
    if status == "suju_only":
        return suju_only(provider, unpriced)
    if status == "provider_only":
        return provider_only(provider)
    if status == "mismatch" and official is not None:
        discounted = list_official is not None and official < list_official
        if suju > official:
            return suju_higher(provider, discounted, unpriced)
        return suju_lower(provider, unpriced)
    if unpriced:
        return _unpriced_hint(unpriced)
    return None
