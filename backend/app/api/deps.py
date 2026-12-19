"""Shared FastAPI dependencies: database session, price book, settings.

FastAPI "dependencies" replace Flask's globals (`g`, `current_app`): a route asks for
what it needs as a parameter, e.g.

    @router.get("/x")
    def x(db: DbSession, book: Book): ...

and FastAPI calls get_db() / get_book() for each request and passes the results in.
The things they hand out are created once at startup (app/main.py) and kept on
`app.state` (like `app.extensions` in Flask).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.api.pet_settings import Presets
from app.budget.mood import MoodRules
from app.cost.prices import PriceBook
from app.web_settings import WebSettings


def get_db(request: Request) -> Iterator[Session]:
    """One database session per request, closed automatically afterwards."""
    with request.app.state.session_factory() as db:
        yield db


def get_book(request: Request) -> PriceBook:
    return request.app.state.book


def get_web_settings(request: Request) -> WebSettings:
    return request.app.state.web_settings


def get_mood_rules(request: Request) -> MoodRules:
    return request.app.state.mood_rules


def get_presets(request: Request) -> Presets:
    return request.app.state.presets


# "Annotated" shortcuts, so routes can write `db: DbSession` instead of
# `db: Session = Depends(get_db)` every time.
DbSession = Annotated[Session, Depends(get_db)]
Book = Annotated[PriceBook, Depends(get_book)]
Web = Annotated[WebSettings, Depends(get_web_settings)]
Rules = Annotated[MoodRules, Depends(get_mood_rules)]
PresetsDep = Annotated[Presets, Depends(get_presets)]
