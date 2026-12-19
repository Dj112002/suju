"""Dashboard pages (Architecture.md section 3.6). Each page is a Jinja template; the
numbers are fetched by Alpine.js from the JSON API, so the pages themselves are simple.

    GET /           overview: money left, today, burn rate, 14-day chart, mood
    GET /events     per-prompt table
    GET /budget     credits (add / edit / delete), $ left, pace, prompts left
    GET /estimate   estimator: idea / plan -> cost range in credits
    GET /settings   SuJu's colour (with preview), mode, quiet hours, messages

Not logged in -> redirected to /login (or /setup on the very first run).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.api.templating import templates
from app.auth.deps import PageUser

router = APIRouter(tags=["pages"], include_in_schema=False)

PAGES = {
    "/": ("overview.html", "Overview"),
    "/events": ("events.html", "Prompts"),
    "/budget": ("budget.html", "Budget"),
    "/estimate": ("estimate.html", "Estimator"),
    "/settings": ("settings.html", "Settings"),
}


def _render(request: Request, user: PageUser, path: str) -> HTMLResponse:
    template, title = PAGES[path]
    return templates.TemplateResponse(
        request,
        template,
        {
            "user": user,
            "csrf_token": user.csrf_token,
            "title": title,
            "active": path,
            "nav": [(p, t) for p, (_, t) in PAGES.items()],
        },
    )


@router.get("/", response_class=HTMLResponse)
def overview_page(request: Request, user: PageUser) -> HTMLResponse:
    return _render(request, user, "/")


@router.get("/events", response_class=HTMLResponse)
def events_page(request: Request, user: PageUser) -> HTMLResponse:
    return _render(request, user, "/events")


@router.get("/budget", response_class=HTMLResponse)
def budget_page(request: Request, user: PageUser) -> HTMLResponse:
    return _render(request, user, "/budget")


@router.get("/estimate", response_class=HTMLResponse)
def estimate_page(request: Request, user: PageUser) -> HTMLResponse:
    return _render(request, user, "/estimate")


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, user: PageUser) -> HTMLResponse:
    return _render(request, user, "/settings")
