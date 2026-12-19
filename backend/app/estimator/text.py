"""Plain-text output for the CLI (the dashboard shows the same data from the API)."""

from __future__ import annotations

from app.estimator.estimate import Estimate, ModelEstimate, Range, TokensByKind, money_str
from app.estimator.service import EstimateResult


def _trio(r: Range) -> str:
    return f"{money_str(r.low)} / {money_str(r.likely)} / {money_str(r.high)}"


def _short(n: int) -> str:
    """1234 -> 1.2k, 4_500_000 -> 4.5M."""
    for size, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "k")):
        if n >= size:
            return f"{n / size:.1f}{suffix}"
    return str(n)


def _tokens(t: TokensByKind) -> str:
    return (
        f"input {_short(t.input)}, output {_short(t.output)}, cache write "
        f"{_short(t.cache_write)}, cache read {_short(t.cache_read)} (total {_short(t.total)})"
    )


def _model_line(m: ModelEstimate, width: int) -> str:
    return f"  {m.name:<{width}}  {_trio(m.credits_usd)}"


def render_estimate(result: EstimateResult, details: bool = True) -> str:
    est: Estimate = result.estimate
    left = [u for u in est.units if u.status != "done"]
    out = [
        f"Estimate: {est.title}  [{est.kind}, {len(est.units)} work unit(s), {len(left)} to do]",
        f"Text: {est.plan_tokens:,} tokens ({est.plan_tokens_method})",
        "",
        est.summary,
        "",
    ]
    width = max(len(m.name) for m in est.models)
    out.append(f"  {'':<{width}}  Credits used (low / likely / high)")
    out += [_model_line(m, width) for m in est.models]
    h = est.headline
    k = h.likely_by_kind
    out += [
        "",
        f"API calls: {est.calls.low:,} / {est.calls.likely:,} / {est.calls.high:,}",
        f"Tokens (likely): {_tokens(h.tokens['likely'])}",
        f"Where the likely {money_str(h.credits_usd.likely)} goes ({h.name}): input "
        f"{money_str(k.input)}, output {money_str(k.output)}, cache write "
        f"{money_str(k.cache_write)}, cache read {money_str(k.cache_read)}",
    ]
    if est.covers_left:
        out.append(f"Your credits left: {est.covers_left.sentence}")
    if details:
        out += ["", "Work units (calls low / likely / high):"]
        for u in est.units:
            if u.status == "done":
                out.append(f"  [done]  {u.title}")
            else:
                tag = " (half left)" if u.status == "partial" else ""
                out.append(
                    f"  {u.size} ({u.items} item{'s' if u.items != 1 else ''})  {u.title}{tag}: "
                    f"{u.calls.low} / {u.calls.likely} / {u.calls.high}"
                )
        out += ["", "How this was worked out:"] + [f"  - {a}" for a in est.assumptions]
    if est.warnings:
        out += ["", "Warnings:"] + [f"  ! {w}" for w in est.warnings]
    if result.estimate_id is not None:
        out += ["", f"Saved as estimate #{result.estimate_id} (title and numbers only)."]
    return "\n".join(out)
