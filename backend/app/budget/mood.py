"""SuJu's mood from your budget and activity (Architecture.md section 4.3).

Pure functions: give them numbers, get a mood back. No database, no clock (the caller
passes `now`), so every rule is easy to test.

Order of the rules (the first one that matches wins):
  1. surprised  the newest prompt cost > 3x your average, or > $0.50 (lasts ~4 s)
  2. broke      < 10 % of credits left (or nothing left)
  3. sleepy     no activity for 20 min, or it's quiet hours. Activity = a prompt, or keyboard/mouse
                use that the desktop pet reports (POST /api/pet/activity), so the dashboard and the
                pet agree even while you type without sending prompts.
  4. worried    10-40 % left, or at the current pace credits last < 1 day
  5. happy      everything else (also when no credits are entered yet)

The thresholds come from config/pet.yaml (see MoodRules for the defaults).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Mood = Literal["happy", "surprised", "worried", "sleepy", "broke"]


class MoodRules(BaseModel):
    """Thresholds from the `mood:` block of config/pet.yaml."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    happy_above_fraction: float = Field(0.40, gt=0, lt=1)
    broke_below_fraction: float = Field(0.10, ge=0, lt=1)
    worried_days_left: float = Field(1.0, ge=0)
    surprised_multiple_of_average: float = Field(3.0, gt=1)
    surprised_above_usd: float = Field(0.50, gt=0)
    surprised_seconds: float = Field(4.0, gt=0)
    sleepy_after_idle_minutes: float = Field(20.0, gt=0)

    @model_validator(mode="after")
    def _broke_below_happy(self) -> MoodRules:
        if self.broke_below_fraction >= self.happy_above_fraction:
            raise ValueError("broke_below_fraction must be smaller than happy_above_fraction")
        return self


def load_mood_rules(path: Path) -> MoodRules:
    """Read config/pet.yaml. A missing file or missing keys keep the defaults."""
    if not path.is_file():
        return MoodRules()
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return MoodRules.model_validate(raw.get("mood") or {})


class QuietHours(BaseModel):
    """Night time when SuJu stays sleepy and quiet. Times are your local clock."""

    enabled: bool = True
    start: time = time(23, 0)
    end: time = time(7, 0)

    def contains(self, local_time: time) -> bool:
        """True if `local_time` is inside the quiet hours (works across midnight)."""
        if not self.enabled or self.start == self.end:
            return False
        if self.start < self.end:  # e.g. 13:00-14:00
            return self.start <= local_time < self.end
        return local_time >= self.start or local_time < self.end  # e.g. 23:00-07:00


@dataclass(frozen=True)
class MoodInputs:
    """Everything the rules look at. Times are naive UTC, like in the database."""

    now: datetime
    # Lowest "fraction of credits left" among providers that have credits (None = no credits).
    fraction_left: float | None = None
    # Fewest "days left at the current pace" among those providers (None = unknown).
    days_left: float | None = None
    # Newest activity (for "idle"): the newest prompt or the pet's last "user active" report,
    # and when we first saw the newest row.
    last_activity: datetime | None = None
    newest_seen_at: datetime | None = None
    newest_cost_usd: float | None = None
    # Average cost of your recent prompts, not counting the newest one.
    average_cost_usd: float | None = None
    in_quiet_hours: bool = False


@dataclass(frozen=True)
class MoodResult:
    mood: Mood
    reason: str  # plain words, shown on the dashboard / pet card


def is_surprising(cost: float | None, average: float | None, rules: MoodRules) -> bool:
    """One prompt cost more than 3x the average, or more than $0.50."""
    if cost is None:
        return False
    if cost > rules.surprised_above_usd:
        return True
    return bool(average) and cost > rules.surprised_multiple_of_average * average


def compute_mood(inp: MoodInputs, rules: MoodRules) -> MoodResult:
    # 1. surprised: only for a few seconds after an expensive prompt arrives.
    if inp.newest_seen_at is not None and is_surprising(
        inp.newest_cost_usd, inp.average_cost_usd, rules
    ):
        age = inp.now - inp.newest_seen_at
        if timedelta(0) <= age <= timedelta(seconds=rules.surprised_seconds):
            return MoodResult("surprised", f"that prompt cost ${inp.newest_cost_usd:.2f}")

    frac = inp.fraction_left
    # 2. broke
    if frac is not None and frac < rules.broke_below_fraction:
        return MoodResult("broke", f"only {max(frac, 0):.0%} of your credits left")

    # 3. sleepy
    if inp.in_quiet_hours:
        return MoodResult("sleepy", "quiet hours")
    idle_limit = timedelta(minutes=rules.sleepy_after_idle_minutes)
    if inp.last_activity is None or inp.now - inp.last_activity >= idle_limit:
        return MoodResult("sleepy", "no activity for a while")

    # 4. worried
    if frac is not None and frac <= rules.happy_above_fraction:
        return MoodResult("worried", f"{frac:.0%} of your credits left")
    if inp.days_left is not None and inp.days_left < rules.worried_days_left:
        return MoodResult("worried", "at this pace your credits run out within a day")

    # 5. happy
    if frac is None:
        return MoodResult("happy", "no credits entered yet")
    return MoodResult("happy", f"{frac:.0%} of your credits left")
