"""Login, logout and first-run setup: JSON API (for the pet / scripts) and HTML forms.

JSON API (section 3.5):
    GET  /api/auth/status    has an account been made? am I logged in? (+ CSRF token)
    POST /api/auth/setup     first run only: create the account and log in      -> 201
    POST /api/auth/login     {"username", "password"} -> session cookie + CSRF token
    POST /api/auth/logout    needs the X-CSRF-Token header                       -> 204
    POST /api/auth/password  {"current_password", "new_password"} (logged in)   -> 204
    GET/PUT/DELETE /api/auth/reset-email   your Gmail for reset codes (Keychain; mailer.py)
    POST /api/auth/reset-email/test        send a test email to yourself

HTML pages (dashboard):
    GET/POST /setup   "create your account" (only while no account exists)
    GET/POST /login
    POST     /logout
    GET/POST /forgot-password   make a one-time reset code in ~/.suju/reset_code (reset.py)
    POST     /forgot-password/email   ...or email it to your Gmail (when set up in Settings)
    POST     /reset-password    code + new password -> logged in, other sessions logged out
"""

from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from app.api.deps import DbSession, Web
from app.api.schemas import (
    AuthOut,
    AuthStatusOut,
    ChangePasswordIn,
    LoginIn,
    ResetEmailIn,
    ResetEmailOut,
    SetupIn,
)
from app.api.templating import templates
from app.auth import mailer, reset
from app.auth.deps import ApiUser, optional_user
from app.auth.sessions import (
    PRELOGIN_CSRF_COOKIE,
    SESSION_COOKIE,
    AccountExistsError,
    CurrentUser,
    authenticate,
    change_password,
    create_account,
    end_session,
    has_account,
    new_token,
    reset_password,
    start_session,
    tokens_match,
)
from app.db.models_web import User
from app.web_settings import WebSettings

api_router = APIRouter(prefix="/api/auth", tags=["auth"])
page_router = APIRouter(tags=["pages"], include_in_schema=False)

OptionalUser = Annotated[CurrentUser | None, Depends(optional_user)]


# ---------------------------------------------------------------------------
# Cookies
# ---------------------------------------------------------------------------


def set_session_cookie(response: Response, token: str, web: WebSettings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=web.session_max_hours * 3600,
        httponly=True,  # JavaScript can't read it
        samesite="strict",  # other sites can't make the browser send it
        secure=False,  # plain http on 127.0.0.1 (nothing leaves your computer)
        path="/",
    )


def _log_in(response: Response, db: DbSession, user: User, web: WebSettings) -> AuthOut:
    token, row = start_session(db, user, web)
    set_session_cookie(response, token, web)
    response.delete_cookie(PRELOGIN_CSRF_COOKIE, path="/")
    return AuthOut(username=user.username, csrf_token=row.csrf_token)


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------


@api_router.get("/status", response_model=AuthStatusOut)
def auth_status(db: DbSession, user: OptionalUser) -> AuthStatusOut:
    return AuthStatusOut(
        has_account=has_account(db),
        logged_in=user is not None,
        username=user.username if user else None,
        csrf_token=user.csrf_token if user else None,
    )


@api_router.post("/setup", response_model=AuthOut, status_code=status.HTTP_201_CREATED)
def api_setup(body: SetupIn, response: Response, db: DbSession, web: Web) -> AuthOut:
    try:
        user = create_account(db, body.username, body.password)
    except AccountExistsError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account already exists") from exc
    return _log_in(response, db, user, web)


@api_router.post("/login", response_model=AuthOut)
def api_login(body: LoginIn, response: Response, db: DbSession, web: Web) -> AuthOut:
    user = authenticate(db, body.username, body.password)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username or password")
    return _log_in(response, db, user, web)


@api_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def api_logout(request: Request, _user: ApiUser, db: DbSession) -> Response:
    end_session(db, request.cookies.get(SESSION_COOKIE))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


@api_router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def api_change_password(body: ChangePasswordIn, user: ApiUser, db: DbSession) -> Response:
    """Settings -> Change password. Other browsers are logged out; this one stays in."""
    if not change_password(
        db, user.user_id, body.current_password, body.new_password, user.session_id
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Your current password is wrong.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@api_router.get("/reset-email", response_model=ResetEmailOut)
def get_reset_email(_user: ApiUser) -> ResetEmailOut:
    config = mailer.load_config()
    return ResetEmailOut(configured=config is not None, address=config.address if config else None)


@api_router.put("/reset-email", response_model=ResetEmailOut)
def put_reset_email(body: ResetEmailIn, _user: ApiUser) -> ResetEmailOut:
    """Save your Gmail address + app password in the Keychain (password never sent back)."""
    address = body.address.strip()
    if not mailer.valid_address(address):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That isn't an email address.")
    if len(mailer.clean_app_password(body.app_password)) < 8:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The app password is too short.")
    mailer.save_config(address, body.app_password)
    return ResetEmailOut(configured=True, address=address)


@api_router.delete("/reset-email", status_code=status.HTTP_204_NO_CONTENT)
def delete_reset_email(_user: ApiUser) -> Response:
    mailer.delete_config()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@api_router.post("/reset-email/test", status_code=status.HTTP_204_NO_CONTENT)
def test_reset_email(request: Request, _user: ApiUser, web: Web) -> Response:
    config = mailer.load_config()
    if config is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Save your Gmail address first.")
    body = "This is a test from SuJu. Password reset codes will arrive like this.\n"
    try:
        request.app.state.send_mail(config, "SuJu test email", body, web.smtp_host, web.smtp_port)
    except mailer.MailError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# HTML pages
# ---------------------------------------------------------------------------


def _auth_page(
    request: Request, name: str, status_code: int = 200, **context: object
) -> HTMLResponse:
    """Render login/setup with a pre-login CSRF token (cookie + hidden form field)."""
    token = request.cookies.get(PRELOGIN_CSRF_COOKIE) or new_token()
    response = templates.TemplateResponse(
        request, name, {"csrf_token": token, **context}, status_code=status_code
    )
    response.set_cookie(
        PRELOGIN_CSRF_COOKIE, token, max_age=3600, httponly=True, samesite="strict", path="/"
    )
    return response


def _prelogin_csrf_ok(request: Request, submitted: str) -> bool:
    return tokens_match(submitted, request.cookies.get(PRELOGIN_CSRF_COOKIE))


def _redirect(url: str) -> RedirectResponse:
    # 303 = "see other": after a POST, the browser does a GET to `url` (like Flask's redirect).
    return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)


@page_router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request, db: DbSession) -> Response:
    if has_account(db):
        return _redirect("/login")
    return _auth_page(request, "setup.html")


@page_router.post("/setup", response_class=HTMLResponse)
def setup_submit(
    request: Request,
    db: DbSession,
    web: Web,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    password_confirm: Annotated[str, Form()],
    csrf_token: Annotated[str, Form()] = "",
) -> Response:
    if has_account(db):
        return _redirect("/login")
    if not _prelogin_csrf_ok(request, csrf_token):
        return _auth_page(request, "setup.html", 403, error="Form expired. Please try again.")

    def again(error: str) -> Response:
        return _auth_page(request, "setup.html", 400, error=error, username=username)

    if password != password_confirm:
        return again("The two passwords are different.")
    try:
        body = SetupIn(username=username, password=password)
    except ValidationError:
        return again("Username: no spaces, up to 50 characters. Password: at least 8 characters.")
    try:
        user = create_account(db, body.username, body.password)
    except AccountExistsError:
        return _redirect("/login")
    response = _redirect("/")
    _log_in(response, db, user, web)
    return response


@page_router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: DbSession, user: OptionalUser) -> Response:
    if not has_account(db):
        return _redirect("/setup")
    if user is not None:
        return _redirect("/")
    return _auth_page(request, "login.html")


@page_router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    db: DbSession,
    web: Web,
    username: Annotated[str, Form(max_length=50)],
    password: Annotated[str, Form(max_length=1024)],
    csrf_token: Annotated[str, Form()] = "",
) -> Response:
    if not _prelogin_csrf_ok(request, csrf_token):
        return _auth_page(request, "login.html", 403, error="Form expired. Please try again.")
    user = authenticate(db, username, password)
    if user is None:
        return _auth_page(
            request, "login.html", 401, error="Wrong username or password.", username=username
        )
    response = _redirect("/")
    _log_in(response, db, user, web)
    return response


@page_router.post("/logout")
def logout_submit(
    request: Request, db: DbSession, user: OptionalUser, csrf_token: Annotated[str, Form()] = ""
) -> Response:
    # Only log out if the form came from our own page (CSRF), so other sites can't
    # log you out. Either way, go to the login page.
    response = _redirect("/login")
    if user is not None and tokens_match(csrf_token, user.csrf_token):
        end_session(db, request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# ---------------------------------------------------------------------------
# Forgotten password (app/auth/reset.py explains why it works this way)
# ---------------------------------------------------------------------------


def _forgot_page(request: Request, status_code: int = 200, **context: object) -> HTMLResponse:
    web: WebSettings = request.app.state.web_settings
    pending = getattr(request.app.state, "pending_reset", None)
    email = mailer.load_config()
    return _auth_page(
        request,
        "forgot_password.html",
        status_code,
        code_file=str(web.reset_code_file),
        minutes=f"{web.reset_code_minutes:g}",
        has_code=pending is not None,
        email_to=mailer.mask(email.address) if email else None,
        **context,
    )


@page_router.get("/forgot-password", response_class=HTMLResponse)
def forgot_page(request: Request, db: DbSession, user: OptionalUser) -> Response:
    if not has_account(db):
        return _redirect("/setup")
    if user is not None:
        return _redirect("/settings")  # logged in: change it in Settings instead
    return _forgot_page(request)


@page_router.post("/forgot-password", response_class=HTMLResponse)
def forgot_submit(
    request: Request, db: DbSession, web: Web, csrf_token: Annotated[str, Form()] = ""
) -> Response:
    if not has_account(db):
        return _redirect("/setup")
    if not _prelogin_csrf_ok(request, csrf_token):
        return _forgot_page(request, 403, error="Form expired. Please try again.")
    request.app.state.pending_reset = reset.issue_code(web.reset_code_file, web.reset_code_minutes)
    return _forgot_page(request, message="A new reset code was written to the file below.")


@page_router.post("/forgot-password/email", response_class=HTMLResponse)
def forgot_email_submit(
    request: Request, db: DbSession, web: Web, csrf_token: Annotated[str, Form()] = ""
) -> Response:
    if not has_account(db):
        return _redirect("/setup")
    if not _prelogin_csrf_ok(request, csrf_token):
        return _forgot_page(request, 403, error="Form expired. Please try again.")
    config = mailer.load_config()
    if config is None:
        return _forgot_page(request, 400, error="No reset email is set up. Use the code file.")
    state = request.app.state
    now = time.monotonic()
    last = getattr(state, "last_reset_email_at", None)
    if last is not None and now - last < web.reset_email_gap_seconds:
        return _forgot_page(
            request, 429, error="An email was just sent. Check your inbox (and spam)."
        )
    code, pending = reset.start_reset(web.reset_code_minutes)
    try:
        state.send_mail(
            config,
            "Your SuJu password reset code",
            mailer.reset_email_body(code, f"{web.reset_code_minutes:g}"),
            web.smtp_host,
            web.smtp_port,
        )
    except mailer.MailError as exc:
        return _forgot_page(request, 502, error=f"{exc} You can still use the code file.")
    state.last_reset_email_at = now
    state.pending_reset = pending  # replaces any earlier code (file or email)
    reset.remove_code_file(web.reset_code_file)
    return _forgot_page(request, message=f"Code sent to {mailer.mask(config.address)}.")


@page_router.post("/reset-password", response_class=HTMLResponse)
def reset_submit(
    request: Request,
    db: DbSession,
    web: Web,
    code: Annotated[str, Form(max_length=64)],
    password: Annotated[str, Form(max_length=1024)],
    password_confirm: Annotated[str, Form(max_length=1024)],
    csrf_token: Annotated[str, Form()] = "",
) -> Response:
    if not _prelogin_csrf_ok(request, csrf_token):
        return _forgot_page(request, 403, error="Form expired. Please try again.")
    if password != password_confirm:
        return _forgot_page(request, 400, error="The two passwords are different.")
    if len(password) < 8:
        return _forgot_page(request, 400, error="The new password needs at least 8 characters.")
    state = request.app.state
    ok, state.pending_reset = reset.check_code(getattr(state, "pending_reset", None), code)
    if not ok:
        if state.pending_reset is None:
            reset.remove_code_file(web.reset_code_file)
            error = "That code is wrong, used or expired. Make a new code and try again."
        else:
            error = f"Wrong code. {state.pending_reset.tries_left} tries left."
        return _forgot_page(request, 400, error=error)
    user = reset_password(db, password)
    reset.remove_code_file(web.reset_code_file)
    if user is None:
        return _redirect("/setup")
    response = _redirect("/")
    _log_in(response, db, user, web)
    return response
