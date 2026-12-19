"""Read an idea or a plan file and split it into work units (Architecture.md 3.4 step 1).

A *work unit* is one chunk of work you'd do in Claude Code: one phase of a plan, one
section, or the whole idea. Each unit gets a size (S / M / L) from how many things it
has to deliver. The estimator then turns sizes into API calls and tokens.

How units are found (first rule that matches wins):
  1. A Markdown table with a "Phase" (or Milestone / Step / Stage) column, like the
     "Build order" table in Architecture.md: one unit per row. A status cell with a
     check mark or "done" means the phase is finished (left out); a yellow circle,
     "partial" or "in progress" means half of it is left.
  2. Headings that start with "Phase" / "Milestone" / "Step" / "Stage": one unit each.
  3. Level-2 headings (## ...), skipping non-work sections such as Glossary,
     Open questions, Decisions, Notes: one unit each.
  4. Otherwise the whole text is one unit (a short idea).

Size of a unit = number of deliverables:
  table row      items in the "Delivers" cell, split at , ; + and full stops
                 (text inside brackets doesn't count)
  heading        bullet points and table rows in that section
  whole idea     word count: up to 30 words = S, up to 120 = M, more = L
  then 1 item = S, 2-4 = M, 5 or more = L.

Nothing here touches the database or the network.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

Size = Literal["S", "M", "L"]
Kind = Literal["idea", "plan"]

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\S")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_PHASE_WORD = re.compile(r"\b(phase|milestone|step|stage)\b", re.IGNORECASE)
_PHASE_HEADING = re.compile(r"^\W*(phase|milestone|step|stage)\b", re.IGNORECASE)
_DELIVERS_COL = re.compile(r"deliver|scope|description|what|details|tasks?\b", re.IGNORECASE)
_STATUS_COL = re.compile(r"status|state|progress", re.IGNORECASE)
_BRACKETS = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
_ITEM_SPLIT = re.compile(r"[,;+]|\.(?:\s|$)")
_MD_NOISE = re.compile(r"[*_`]+")
_DONE = re.compile(r"✅|✔|☑|\bdone\b|\bcomplete(d)?\b|\bfinished\b", re.IGNORECASE)
_PARTIAL = re.compile(r"🟡|🚧|\bpartial(ly)?\b|\bin progress\b|\bpending\b|\bwip\b", re.IGNORECASE)
# Level-2 sections that describe the plan rather than being work to build.
_NOT_WORK = re.compile(
    r"glossary|open (questions|notes)|notes?\b|decision|references?|appendix|contents|"
    r"changelog|status|how to try|tech choices|dependencies|build order|overview|"
    r"at a glance|what we are building|security|privacy|configuration",
    re.IGNORECASE,
)

IDEA_MAX_WORDS_S = 30
IDEA_MAX_WORDS_M = 120


@dataclass(frozen=True)
class WorkUnit:
    title: str
    size: Size
    items: int  # number of deliverables the size came from
    status: Literal["todo", "partial", "done"] = "todo"

    @property
    def weight(self) -> Decimal:
        """How much of the unit is still to do: 1, 0.5 (partly done) or 0 (done)."""
        return {"todo": Decimal(1), "partial": Decimal("0.5"), "done": Decimal(0)}[self.status]


@dataclass(frozen=True)
class ParsedPlan:
    kind: Kind
    title: str
    units: list[WorkUnit]
    method: str  # which rule found the units, for the assumptions list
    words: int
    chars: int
    notes: list[str] = field(default_factory=list)

    @property
    def remaining_units(self) -> list[WorkUnit]:
        return [u for u in self.units if u.status != "done"]


# ---------------------------------------------------------------------------
# Token counting of the plan text itself (Architecture.md 3.4 step 2)
# ---------------------------------------------------------------------------


def approx_tokens(text: str) -> int:
    """Quick local token estimate (no network). Usually within about 20 %.

    Claude's tokenizers give roughly 1 token per 4 characters of English, or about
    4 tokens per 3 words; Markdown tables, code and non-English text use more. We take
    the larger of the two so we don't under-count.
    """
    if not text:
        return 0
    words = len(text.split())
    return max(math.ceil(len(text) / 4), math.ceil(words * 4 / 3))


KEYRING_SERVICE = "suju"
KEYRING_USERNAME = "anthropic_api_key"


def count_tokens_anthropic(text: str, model: str = "claude-opus-5-5") -> int:  # pragma: no cover
    """Exact token count from Anthropic's count-tokens endpoint (OPTIONAL, costs nothing,
    but sends the text to Anthropic). Never called by tests or by default.

    The API key is read from the OS keychain (service "suju", user "anthropic_api_key"),
    never from files. Save it once with:
        .venv/bin/python -c "import keyring, getpass; keyring.set_password(
            'suju', 'anthropic_api_key', getpass.getpass('key: '))"
    Needs the `anthropic` package (`pip install anthropic`), which isn't a dependency yet.
    """
    try:
        import keyring
        from anthropic import Anthropic
    except ImportError as exc:
        raise RuntimeError(
            "Exact token counting needs the 'anthropic' and 'keyring' packages."
        ) from exc
    api_key = keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
    if not api_key:
        raise RuntimeError("No Anthropic API key in the keychain (service 'suju').")
    client = Anthropic(api_key=api_key)
    result = client.messages.count_tokens(model=model, messages=[{"role": "user", "content": text}])
    return result.input_tokens


# ---------------------------------------------------------------------------
# Markdown helpers
# ---------------------------------------------------------------------------


def _clean(text: str) -> str:
    """Strip Markdown emphasis and extra spaces from a cell or heading."""
    return " ".join(_MD_NOISE.sub("", text).split())


def _cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [c.strip() for c in stripped.split("|")]


def _tables(lines: list[str]) -> list[tuple[list[str], list[list[str]]]]:
    """Every Markdown table as (header cells, body rows)."""
    tables = []
    i = 0
    while i < len(lines) - 1:
        if lines[i].lstrip().startswith("|") and _TABLE_SEP.match(lines[i + 1]):
            header = _cells(lines[i])
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append(_cells(lines[j]))
                j += 1
            tables.append((header, rows))
            i = j
        else:
            i += 1
    return tables


def count_items(text: str) -> int:
    """Number of deliverables in a description like "FastAPI, login, settings"."""
    text = _clean(text)
    while _BRACKETS.search(text):  # nested brackets: remove innermost first
        text = _BRACKETS.sub("", text)
    parts = [p.strip() for p in _ITEM_SPLIT.split(text)]
    return max(1, sum(1 for p in parts if re.search(r"\w", p)))


def size_for_items(items: int) -> Size:
    if items <= 1:
        return "S"
    if items <= 4:
        return "M"
    return "L"


def size_for_words(words: int) -> Size:
    if words <= IDEA_MAX_WORDS_S:
        return "S"
    if words <= IDEA_MAX_WORDS_M:
        return "M"
    return "L"


def _status(text: str) -> Literal["todo", "partial", "done"]:
    # Check "partial" first: "🟡 iPhone done, Android pending" is partly done.
    if _PARTIAL.search(text):
        return "partial"
    if _DONE.search(text):
        return "done"
    return "todo"


# ---------------------------------------------------------------------------
# The four rules
# ---------------------------------------------------------------------------


def _table_score(header: list[str]) -> int:
    """How much a table looks like a list of phases (0 = not at all).

    "Phase"/"Milestone" columns beat "Step"/"Stage" ones (a "Step" column is often a
    how-to list), and a "Delivers" or "Status" column makes it more likely.
    """
    words = [m.group(1).lower() for h in header if (m := _PHASE_WORD.search(h))]
    if not words:
        return 0
    score = 4 if {"phase", "milestone"} & set(words) else 1
    score += any(_DELIVERS_COL.search(h) for h in header)
    score += any(_STATUS_COL.search(h) for h in header)
    return score


def _units_from_phase_table(lines: list[str]) -> list[WorkUnit]:
    candidates = [(h, r) for h, r in _tables(lines) if _table_score(h) and r]
    if not candidates:
        return []
    # Best-scoring table; the first one wins a tie (max() keeps the first).
    header, rows = max(candidates, key=lambda t: _table_score(t[0]))
    phase_col = next(i for i, h in enumerate(header) if _PHASE_WORD.search(h))
    deliver_col = next(
        (i for i, h in enumerate(header) if i != phase_col and _DELIVERS_COL.search(h)), None
    )
    status_col = next((i for i, h in enumerate(header) if _STATUS_COL.search(h)), None)
    units = []
    for row in rows:
        if phase_col >= len(row) or not _clean(row[phase_col]):
            continue
        if deliver_col is not None and deliver_col < len(row):
            description = row[deliver_col]
        else:
            description = " ".join(c for i, c in enumerate(row) if i not in (phase_col, status_col))
        has_status = status_col is not None and status_col < len(row)
        items = count_items(description)
        units.append(
            WorkUnit(
                title=_clean(row[phase_col]),
                size=size_for_items(items),
                items=items,
                status=_status(row[status_col]) if has_status else "todo",
            )
        )
    return units


def _sections(lines: list[str]) -> list[tuple[int, str, list[str]]]:
    """(heading level, heading text, body lines) for each heading."""
    sections: list[tuple[int, str, list[str]]] = []
    in_code = False
    for line in lines:
        if line.lstrip().startswith("```"):
            in_code = not in_code
        m = None if in_code else _HEADING.match(line)
        if m:
            sections.append((len(m.group(1)), _clean(m.group(2)), []))
        elif sections:
            sections[-1][2].append(line)
    return sections


def _unit_from_section(title: str, body: list[str]) -> WorkUnit:
    bullets = sum(1 for b in body if _BULLET.match(b))
    table_rows = sum(1 for t in _tables(body) for _ in t[1])
    items = max(1, bullets + table_rows)
    return WorkUnit(title=title, size=size_for_items(items), items=items, status=_status(title))


def _units_from_phase_headings(lines: list[str]) -> list[WorkUnit]:
    return [
        _unit_from_section(title, body)
        for _level, title, body in _sections(lines)
        if _PHASE_HEADING.match(title)
    ]


def _units_from_h2(lines: list[str]) -> list[WorkUnit]:
    # Gather each level-2 section together with its sub-sections.
    units = []
    current: tuple[str, list[str]] | None = None
    for level, title, body in _sections(lines):
        if level <= 2:
            if current:
                units.append(current)
            current = (title, list(body)) if level == 2 else None
        elif current:
            current[1].extend(body)
    if current:
        units.append(current)
    return [_unit_from_section(t, b) for t, b in units if not _NOT_WORK.search(t)]


def _title_of(text: str, lines: list[str]) -> str:
    for line in lines:
        m = _HEADING.match(line)
        if m and len(m.group(1)) == 1:
            return _clean(m.group(2))[:120]
    first = next((ln.strip() for ln in lines if ln.strip()), "")
    first = _clean(first.lstrip("#").strip())
    return (first[:77] + "...") if len(first) > 80 else first or "Untitled idea"


def looks_like_plan(text: str) -> bool:
    lines = text.splitlines()
    headings = sum(1 for ln in lines if _HEADING.match(ln))
    return headings >= 2 or bool(_tables(lines)) or len(text.split()) > 300


def parse_plan(text: str, kind: Kind | None = None, title: str | None = None) -> ParsedPlan:
    """Split an idea or a plan into work units (see the module docstring for the rules)."""
    lines = text.splitlines()
    words = len(text.split())
    kind = kind or ("plan" if looks_like_plan(text) else "idea")
    title = (title or _title_of(text, lines)).strip()[:200]
    notes: list[str] = []

    units: list[WorkUnit] = []
    method = ""
    if kind == "plan":
        for rule, name in (
            (_units_from_phase_table, "rows of the phase / build-order table"),
            (_units_from_phase_headings, "'Phase ...' headings"),
            (_units_from_h2, "level-2 (##) sections"),
        ):
            units = rule(lines)
            if units:
                method = name
                break
        if units and not any(u.status != "done" for u in units):
            notes.append("Every phase in the plan is marked done, so nothing is left to build.")
    if not units:
        size = size_for_words(words)
        units = [WorkUnit(title=title, size=size, items=1)]
        method = f"the whole text as one unit ({words} words -> size {size})"
    return ParsedPlan(
        kind=kind,
        title=title,
        units=units,
        method=method,
        words=words,
        chars=len(text),
        notes=notes,
    )
