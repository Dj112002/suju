"""Settings (Architecture.md sections 3.5, 4.4).

GET /api/settings                     pet settings + the resolved SuJu colours
                                      (also readable with the desktop pet's token: the
                                      cat follows what you pick on the website)
PUT /api/settings                     change some of them (send only what changes)
GET /api/settings/presets             coat / eye presets from config/coats.yaml
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import DbSession, PresetsDep
from app.api.pet_settings import (
    PetSettings,
    PetSettingsUpdate,
    Presets,
    load_pet_settings,
    resolve_colors,
    update_pet_settings,
)
from app.api.schemas import PetSettingsOut
from app.auth.deps import require_api_user, require_reader

router = APIRouter(
    prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_api_user)]
)
reader_router = APIRouter(
    prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_reader)]
)


def _out(settings: PetSettings, presets: Presets) -> PetSettingsOut:
    return PetSettingsOut(**settings.model_dump(), colors=resolve_colors(settings, presets))


@reader_router.get("", response_model=PetSettingsOut)
def get_settings(db: DbSession, presets: PresetsDep) -> PetSettingsOut:
    return _out(load_pet_settings(db, presets), presets)


@router.put("", response_model=PetSettingsOut)
def put_settings(body: PetSettingsUpdate, db: DbSession, presets: PresetsDep) -> PetSettingsOut:
    try:
        saved = update_pet_settings(db, presets, body)
    except ValueError as exc:  # unknown preset id, custom colour missing, ...
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _out(saved, presets)


@router.get("/presets", response_model=Presets)
def get_presets(presets: PresetsDep) -> Presets:
    return presets
