"""Jinja templates for the dashboard (backend/templates/), like Flask's render_template.

    return templates.TemplateResponse(request, "overview.html", {"user": user})

The front-end libraries are vendored in backend/static/vendor/ (no CDN at runtime);
their file names are kept here so upgrading means changing one line.
"""

from __future__ import annotations

from fastapi.templating import Jinja2Templates

from app.config import BACKEND_DIR

TEMPLATES_DIR = BACKEND_DIR / "templates"
STATIC_DIR = BACKEND_DIR / "static"

templates = Jinja2Templates(directory=TEMPLATES_DIR)
templates.env.globals["vendor"] = {
    "alpine": "/static/vendor/alpinejs-3.17.6.min.js",
    "tailwind": "/static/vendor/tailwindcss-browser-4.3.5.js",
}
