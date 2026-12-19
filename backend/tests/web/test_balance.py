""" "My balance is $X" on the Budget page (app/budget/credits.py set_balance).

The real case it fixes: the Console balance was typed in as a credit AFTER some money was
already spent that day, so SuJu took that spending off twice and showed too little left.
"""

import pytest

from tests.web.test_web_api import minutes_ago, state
from tests.web.web_helpers import add_event


def left(c) -> float:
    return c.get("/api/budget").json()["providers"][0]["usd_left"]


def set_balance(c, amount, provider="anthropic"):
    return c.post("/api/credits/balance", json={"provider": provider, "balance_usd": amount})


def test_balance_fixes_the_double_counted_day(auth_client):
    with state(auth_client).session_factory() as db:
        add_event(db, when=minutes_ago(5), cost=9.0)  # spent before the balance was typed in
    auth_client.post("/api/credits", json={"provider": "anthropic", "amount_usd": 180})
    assert left(auth_client) == pytest.approx(171.0)  # $9 taken off twice

    r = set_balance(auth_client, 178)
    assert r.status_code == 200
    body = r.json()
    assert body["usd_left"] == pytest.approx(178.0)
    assert body["adjustment"]["amount_usd"] == pytest.approx(7.0)
    assert body["adjustment"]["note"] == "Balance set to $178.00"
    assert left(auth_client) == pytest.approx(178.0)

    again = set_balance(auth_client, 178).json()  # already matches: nothing added
    assert again["adjustment"] is None and again["usd_left"] == pytest.approx(178.0)
    assert len(auth_client.get("/api/credits").json()) == 2


def test_lower_balance_adds_a_negative_entry_and_delete_undoes_it(auth_client):
    auth_client.post("/api/credits", json={"provider": "anthropic", "amount_usd": 50})
    entry = set_balance(auth_client, 42.5).json()["adjustment"]
    assert entry["amount_usd"] == pytest.approx(-7.5) and left(auth_client) == pytest.approx(42.5)
    assert auth_client.delete(f"/api/credits/{entry['id']}").status_code == 204
    assert left(auth_client) == pytest.approx(50.0)  # undone


def test_balance_without_any_credits_yet(auth_client):
    with state(auth_client).session_factory() as db:
        add_event(db, when=minutes_ago(5), cost=4.0)
    body = set_balance(auth_client, 25).json()
    assert body["usd_left"] == pytest.approx(25.0) and left(auth_client) == pytest.approx(25.0)


def test_balance_checks_input_and_login(auth_client):
    assert set_balance(auth_client, -1).status_code == 422
    assert set_balance(auth_client, 5, provider="nope").status_code == 422
    auth_client.headers.pop("X-CSRF-Token", None)
    assert set_balance(auth_client, 5).status_code == 403
    auth_client.cookies.clear()
    assert set_balance(auth_client, 5).status_code == 401


def test_budget_page_has_the_balance_form(auth_client):
    html = auth_client.get("/budget").text
    assert "My balance is" in html and "setBalance()" in html
