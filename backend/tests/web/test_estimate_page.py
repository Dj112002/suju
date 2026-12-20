"""The Estimator page (/estimate) and the two read endpoints it uses:
GET /api/estimate/models and GET /api/estimates. Runs against the full app (login, CSRF).
"""

import re

import pytest

from tests.web.web_helpers import PASSWORD, USERNAME

IDEA = "Add a CSV export button to the Prompts page"
SECRET_PLAN = """# Secret plan

| Phase | Delivers | Status |
|---|---|---|
| Core | parser, pricing, report | |
"""


def estimate(client, **body):
    r = client.post("/api/estimate", json={"text": IDEA, **body})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


def test_estimate_page_renders(auth_client):
    r = auth_client.get("/estimate")
    assert r.status_code == 200
    assert 'x-data="estimator"' in r.text
    # Its own script, loaded before Alpine.js so the component is registered in time.
    assert r.text.index("/static/js/estimate.js") < r.text.index("/static/vendor/alpinejs-")
    # No CDNs: nothing is loaded from another site (plain links, like the credit footer, are fine).
    assert not re.search(r'(src|<link[^>]*href)="https?://', r.text)
    assert 'name="csrf-token" content=""' not in r.text  # POSTs get the CSRF token
    # Privacy: saving the text is an opt-in checkbox that starts unticked.
    assert "Also save the full text with this estimate" in r.text
    assert auth_client.get("/static/js/estimate.js").status_code == 200


def test_estimate_page_needs_login(client):
    r = client.get("/estimate", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/setup"
    # Once an account exists, a browser without the session cookie goes to /login.
    client.post("/api/auth/setup", json={"username": USERNAME, "password": PASSWORD})
    client.cookies.clear()
    r = client.get("/estimate", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


@pytest.mark.parametrize("path", ["/", "/budget", "/estimate"])
def test_nav_links_to_the_estimator(auth_client, path):
    html = auth_client.get(path).text
    assert 'href="/estimate"' in html and ">Estimator</a>" in html
    current = '<a href="/estimate"' in html and 'aria-current="page">Estimator' in html
    assert current == (path == "/estimate")


def test_pages_show_no_tax_or_card_limit(auth_client):
    for path in ("/budget", "/estimate"):
        html = auth_client.get(path).text.lower()
        assert 'id="tax"' not in html and "tax" not in html and "card limit" not in html


# ---------------------------------------------------------------------------
# GET /api/estimate/models
# ---------------------------------------------------------------------------


def test_model_choices(auth_client):
    r = auth_client.get("/api/estimate/models")
    assert r.status_code == 200
    choices = r.json()
    anthropic = {m["key"]: m for m in choices["anthropic"]}
    defaults = {k for k, m in anthropic.items() if m["default"]}
    assert defaults == {"claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"}
    assert anthropic["claude-opus-5-5"]["name"] == "Claude Opus 5.5"
    # OpenAI models can be picked, but none is compared by default.
    assert choices["openai"] and not any(m["default"] for m in choices["openai"])


def test_read_endpoints_need_login(client):
    assert client.get("/api/estimate/models").status_code == 401
    assert client.get("/api/estimates").status_code == 401


# ---------------------------------------------------------------------------
# GET /api/estimates
# ---------------------------------------------------------------------------


def test_recent_estimates_newest_first_without_text(auth_client):
    assert auth_client.get("/api/estimates").json() == []

    first = estimate(auth_client, title="First idea")
    second = estimate(auth_client, text=SECRET_PLAN, store_full_text=True)
    estimate(auth_client, title="Not kept", save=False)

    r = auth_client.get("/api/estimates")
    assert r.status_code == 200
    rows = r.json()
    assert [row["id"] for row in rows] == [second["estimate_id"], first["estimate_id"]]
    assert [row["idea_title"] for row in rows] == ["Secret plan", "First idea"]
    assert [row["has_full_text"] for row in rows] == [True, False]
    # Numbers match what /api/estimate answered (credits only).
    head = first["estimate"]["headline"]
    old = rows[1]
    assert old["kind"] == "idea" and old["provider"] == "anthropic"
    assert old["likely_usd"] == pytest.approx(float(head["credits_usd"]["likely"]))
    assert "likely_card_usd" not in old and "tax_rate" not in old
    assert old["ts"].endswith("Z") or old["ts"].endswith("+00:00")
    # Privacy: the saved text is never sent back.
    assert "parser, pricing" not in r.text
    assert all("full_text" not in row for row in rows)

    assert len(auth_client.get("/api/estimates", params={"limit": 1}).json()) == 1
    assert auth_client.get("/api/estimates", params={"limit": 0}).status_code == 422
    assert auth_client.get("/api/estimates", params={"limit": 101}).status_code == 422


# ---------------------------------------------------------------------------
# What the page relies on from the existing endpoints
# ---------------------------------------------------------------------------


def test_billing_and_topup_endpoints_are_gone(auth_client):
    assert auth_client.get("/api/settings/billing").status_code == 404
    assert auth_client.put("/api/settings/billing/anthropic", json={}).status_code in (404, 405)
    assert auth_client.post("/api/topup-plan", json={"limit_usd": "10"}).status_code == 404


def test_estimate_posts_need_csrf(auth_client):
    auth_client.headers.pop("X-CSRF-Token")
    assert auth_client.post("/api/estimate", json={"text": IDEA}).status_code == 403
