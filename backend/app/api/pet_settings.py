"""Pet settings (Architecture.md sections 4.4, 4.7, 6): mode, coat, eyes, quiet hours, ...

Stored in the `settings` table as one row per top-level field (key -> JSON value).
Anything not saved yet uses the defaults below; the coat/eye defaults come from
config/coats.yaml.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.budget.mood import QuietHours
from app.db.models_web import Setting

# 8 hex digits, alpha first (e.g. "FFA7B4CB"), same format as coats.yaml and Rive.
Argb = Annotated[str, StringConstraints(pattern=r"^[0-9A-Fa-f]{8}$", to_upper=True)]

# Message categories from section 4.7 (the ones the desktop pet uses). "reminders" is
# opt-in, the rest start on. The phone app's battery topics (charging, fully_charged,
# unplugged, low_battery) were removed with it; saved values for them are ignored.
MessageCategory = Literal[
    "greeting",
    "time_of_day",
    "reminders",
    "idle",
    "spend",
    "budget",
]
DEFAULT_CATEGORIES: dict[str, bool] = {
    "greeting": True,
    "time_of_day": True,
    "reminders": False,
    "idle": True,
    "spend": True,
    "budget": True,
}
CUSTOM = "custom"  # coat/eyes value meaning "use the custom_* colours"


# ---------------------------------------------------------------------------
# Colour presets (config/coats.yaml)
# ---------------------------------------------------------------------------


class CoatPreset(BaseModel):
    id: str
    label: str
    furColor: Argb  # same names as the Rive view model
    furShade: Argb


class EyePreset(BaseModel):
    id: str
    label: str
    eyeColor: Argb


class PresetDefaults(BaseModel):
    coat: str
    eyes: str


class Presets(BaseModel):
    version: int
    defaults: PresetDefaults
    coats: list[CoatPreset]
    eyes: list[EyePreset]

    def coat(self, preset_id: str) -> CoatPreset | None:
        return next((c for c in self.coats if c.id == preset_id), None)

    def eye(self, preset_id: str) -> EyePreset | None:
        return next((e for e in self.eyes if e.id == preset_id), None)


@lru_cache
def load_presets(path: Path) -> Presets:
    with open(path, encoding="utf-8") as fh:
        return Presets.model_validate(yaml.safe_load(fh))


# ---------------------------------------------------------------------------
# The settings themselves
# ---------------------------------------------------------------------------


class Pin(BaseModel):
    pinned: bool = False
    x: int | None = None  # screen position when pinned (desktop pet)
    y: int | None = None


class PetSettings(BaseModel):
    """All pet settings. Saved field by field in the `settings` table."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["normal", "developer"] = "developer"
    coat: str = "blue_grey"  # a coat preset id, or "custom"
    eyes: str = "ocean_blue"  # an eye preset id, or "custom"
    custom_fur_color: Argb | None = None
    custom_fur_shade: Argb | None = None
    custom_eye_color: Argb | None = None
    quiet_hours: QuietHours = Field(default_factory=QuietHours)
    message_categories: dict[MessageCategory, bool] = Field(
        default_factory=lambda: dict(DEFAULT_CATEGORIES)
    )
    pin: Pin = Field(default_factory=Pin)
    wander: bool = True
    visible: bool = True  # show SuJu on the desktop (the website's Show/Hide switch)


class PetSettingsUpdate(BaseModel):
    """Body of PUT /api/settings: send only the fields you want to change."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["normal", "developer"] | None = None
    coat: str | None = None
    eyes: str | None = None
    custom_fur_color: Argb | None = None
    custom_fur_shade: Argb | None = None
    custom_eye_color: Argb | None = None
    quiet_hours: QuietHours | None = None
    message_categories: dict[MessageCategory, bool] | None = None  # merged, not replaced
    pin: Pin | None = None
    wander: bool | None = None
    visible: bool | None = None


class ResolvedColors(BaseModel):
    """The colours to put on SuJu (Rive view-model property names, ARGB hex)."""

    furColor: str
    furShade: str
    eyeColor: str


def load_pet_settings(db: Session, presets: Presets) -> PetSettings:
    """Saved settings on top of the defaults. A broken saved value falls back to default."""
    values: dict[str, object] = {"coat": presets.defaults.coat, "eyes": presets.defaults.eyes}
    for row in db.scalars(select(Setting).where(Setting.key.in_(PetSettings.model_fields))):
        values[row.key] = row.value
    cats = values.get("message_categories")
    if isinstance(cats, dict):  # drop retired topics (e.g. the phone's battery lines)
        values["message_categories"] = {k: v for k, v in cats.items() if k in DEFAULT_CATEGORIES}
    try:
        settings = PetSettings.model_validate(values)
    except ValidationError:
        # Keep the good keys, drop the ones that no longer validate.
        good = {}
        for key, value in values.items():
            try:
                PetSettings.model_validate({key: value})
                good[key] = value
            except ValidationError:
                pass
        settings = PetSettings.model_validate(good)
    # New categories added in a later version start with their default.
    settings.message_categories = {**DEFAULT_CATEGORIES, **settings.message_categories}
    return settings


def update_pet_settings(db: Session, presets: Presets, update: PetSettingsUpdate) -> PetSettings:
    """Apply a partial update, check it, save the changed keys. Raises ValueError if invalid."""
    current = load_pet_settings(db, presets)
    changes = update.model_dump(exclude_unset=True)
    if "message_categories" in changes:
        changes["message_categories"] = {
            **current.message_categories,
            **(changes["message_categories"] or {}),
        }
    merged = PetSettings.model_validate({**current.model_dump(), **changes})
    resolve_colors(merged, presets)  # raises ValueError for an unknown preset id

    saved = {row.key: row for row in db.scalars(select(Setting))}
    for key in changes:
        value = merged.model_dump(mode="json")[key]
        row = saved.get(key)
        if row is None:
            db.add(Setting(key=key, value=value))
        else:
            row.value = value
    db.commit()
    return merged


def resolve_colors(settings: PetSettings, presets: Presets) -> ResolvedColors:
    """Turn coat/eyes choices into the three ARGB colours. ValueError if a choice is unknown."""
    if settings.coat == CUSTOM:
        if not (settings.custom_fur_color and settings.custom_fur_shade):
            raise ValueError("coat 'custom' needs custom_fur_color and custom_fur_shade")
        fur, shade = settings.custom_fur_color, settings.custom_fur_shade
    else:
        coat = presets.coat(settings.coat)
        if coat is None:
            raise ValueError(f"unknown coat preset: {settings.coat}")
        fur, shade = coat.furColor, coat.furShade
    if settings.eyes == CUSTOM:
        if not settings.custom_eye_color:
            raise ValueError("eyes 'custom' needs custom_eye_color")
        eye = settings.custom_eye_color
    else:
        preset = presets.eye(settings.eyes)
        if preset is None:
            raise ValueError(f"unknown eye preset: {settings.eyes}")
        eye = preset.eyeColor
    return ResolvedColors(furColor=fur, furShade=shade, eyeColor=eye)
