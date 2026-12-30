"""FastAPI dependencies that protect routes (like Flask-Login's @login_required).

    ApiUser   for JSON API routes: 401 if not logged in; for POST/PUT/PATCH/DELETE also
              403 unless the request carries the session's CSRF token
              (header `X-CSRF-Token`, or a `csrf_token` form field).
    PageUser  for HTML pages: sends you to /login (or /setup on first run) instead.

Usage:
    @router.get("/api/thing")
    def thing(user: ApiUser): ...
or for a whole router:
    router = APIRouter(dependencies=[Depends(require_api_user)])
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from app.api.deps import DbSession, Web
from app.auth.pet_token import is_pet_request
from app.auth.sessions import SESSION_COOKIE, CurrentUser, has_account, load_session, tokens_match

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_HEADER = "x-csrf-token"
CSRF_FIELD = "csrf_token"


class LoginRequiredError(Exception):
    """Raised by page routes; app/main.py turns it into a redirect to /login or /setup."""

    def __init__(self, has_account: bool):
        self.has_account = has_account


def optional_user(request: Request, db: DbSession, web: Web) -> CurrentUser | None:
    """The logged-in user, or None. Never fails."""
    return load_session(db, request.cookies.get(SESSION_COOKIE), web)


async def submitted_csrf_token(request: Request) -> str | None:
    """The CSRF token the client sent: header first, then a form field."""
    header = request.headers.get(CSRF_HEADER)
    if header:
        return header
    content_type = request.headers.get("content-type", "")
    if content_type.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
        form = await request.form()  # Starlette caches this, so Form(...) params still work
        value = form.get(CSRF_FIELD)
        return value if isinstance(value, str) else None
    return None


async def require_api_user(
    request: Request, user: Annotated[CurrentUser | None, Depends(optional_user)]
) -> CurrentUser:
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    if request.method in UNSAFE_METHODS:
        if not tokens_match(await submitted_csrf_token(request), user.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing or wrong CSRF token")
    return user


def require_page_user(
    db: DbSession, user: Annotated[CurrentUser | None, Depends(optional_user)]
) -> CurrentUser:
    if user is None:
        raise LoginRequiredError(has_account=has_account(db))
    return user


def require_reader(
    request: Request, user: Annotated[CurrentUser | None, Depends(optional_user)]
) -> None:
    """Read-only GET routes: the login cookie, or the desktop pet's token (pet_token.py)."""
    if request.method != "GET":  # safety net: the pet token never gets write access
        raise HTTPException(status.HTTP_405_METHOD_NOT_ALLOWED, "Read-only")
    if user is None and not is_pet_request(request):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")


def require_pet(request: Request) -> None:
    """Only the desktop pet's token (from this computer). Used by POST /api/pet/activity alone."""
    if not is_pet_request(request):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Pet token required")


ApiUser = Annotated[CurrentUser, Depends(require_api_user)]
PageUser = Annotated[CurrentUser, Depends(require_page_user)]
