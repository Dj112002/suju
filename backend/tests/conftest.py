"""Shared test fixtures.

All test data is synthetic (tests/fixtures/projects/...). Tests never touch the real
~/.claude folder or the real database: every test gets its own temporary folder.
"""

import shutil
from pathlib import Path

import keyring
import pytest
from keyring.errors import PasswordDeleteError

from app.config import BACKEND_DIR, Settings
from app.cost.prices import load_price_book
from app.db.session import init_db, make_engine, make_session_factory

FIXTURES = Path(__file__).parent / "fixtures"
PRICES_FILE = BACKEND_DIR / "config" / "prices.yaml"
PROJECT = "-Users-test-demo"


@pytest.fixture(autouse=True)
def _no_real_pet_token(tmp_path, monkeypatch):
    """Safety net: any WebSettings made in a test writes its pet token to a temp folder."""
    monkeypatch.setenv("SUJU_PET_TOKEN_FILE", str(tmp_path / "pet_token_env"))
    monkeypatch.setenv("SUJU_RESET_CODE_FILE", str(tmp_path / "reset_code_env"))


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch):
    """Safety net: the OS Keychain is a dict in every test (never the real Keychain)."""
    store: dict[tuple[str, str], str] = {}

    def delete_password(service, user):
        if (service, user) not in store:
            raise PasswordDeleteError("not found")
        del store[(service, user)]

    monkeypatch.setattr(keyring, "get_password", lambda service, user: store.get((service, user)))
    monkeypatch.setattr(keyring, "set_password", lambda s, u, v: store.__setitem__((s, u), v))
    monkeypatch.setattr(keyring, "delete_password", delete_password)
    return store


@pytest.fixture(scope="session")
def book():
    """The real prices.yaml, loaded once."""
    return load_price_book(PRICES_FILE)


@pytest.fixture
def projects_dir(tmp_path):
    """A copy of the synthetic Claude Code projects folder (safe to append to)."""
    dest = tmp_path / "projects"
    shutil.copytree(FIXTURES / "projects", dest)
    return dest


@pytest.fixture
def session_factory(tmp_path):
    engine = make_engine(tmp_path / "test.db")
    init_db(engine)
    return make_session_factory(engine)


@pytest.fixture
def db(session_factory):
    with session_factory() as session:
        yield session


@pytest.fixture
def settings(tmp_path, projects_dir):
    return Settings(
        db_path=tmp_path / "cli.db",
        claude_projects_dir=projects_dir,
        prices_file=PRICES_FILE,
    )
