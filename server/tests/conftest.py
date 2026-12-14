"""Database tests run against a real Postgres named by FILEMIND_TEST_DATABASE_URL.

Its contents are wiped, so never point it at a database you care about.
Without the variable those tests are skipped; CI always sets it.
"""

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

TEST_DB_URL = os.environ.get("FILEMIND_TEST_DATABASE_URL")

os.environ["FILEMIND_DATABASE_URL"] = TEST_DB_URL or "postgresql+psycopg://unused@127.0.0.1/unused"
os.environ["FILEMIND_JWT_SECRET"] = "test-secret-" + "x" * 32
os.environ["FILEMIND_COOKIE_SECURE"] = "false"  # TestClient talks plain http
os.environ["FILEMIND_STORAGE_DIR"] = tempfile.mkdtemp(prefix="filemind-test-files-")

from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Role, User  # noqa: E402


def alembic_config() -> Config:
    cfg = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", TEST_DB_URL or "")
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    if not TEST_DB_URL:
        pytest.skip("FILEMIND_TEST_DATABASE_URL is not set")
    cfg = alembic_config()
    # Down then up on every run, so the downgrade path stays tested too.
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(TEST_DB_URL)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with engine.begin() as conn:
        tables = (
            "users, refresh_tokens, audit_log, workers, tasks, documents, pages, chunks, queries,"
            " boards, model_config"
        )
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    with Session(engine, expire_on_commit=False) as session:
        yield session


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


PASSWORD = "correct horse battery"


@pytest.fixture
def make_user(db: Session):
    def _make(email: str, role: Role = Role.EMPLOYEE, *, active: bool = True) -> User:
        user = User(email=email, password_hash=hash_password(PASSWORD), role=role, is_active=active)
        db.add(user)
        db.commit()
        return user

    return _make


@pytest.fixture
def login(client: TestClient):
    """Log in and return the Authorization header for the access token."""

    def _login(email: str, password: str = PASSWORD) -> dict[str, str]:
        r = client.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    return _login


@pytest.fixture
def register(client, make_user, login):
    """Register a worker through the admin API; it says it can GENERATE."""
    make_user("root@corp.lan", Role.ADMIN)
    admin = login("root@corp.lan")

    def _new(name: str, caps=("GENERATE",)) -> dict[str, str]:
        token = client.post("/api/admin/workers", json={"name": name}, headers=admin).json()
        auth = {"Authorization": f"Bearer {token['token']}"}
        client.post("/api/worker/heartbeat", json={"capabilities": list(caps)}, headers=auth)
        return auth

    _new.admin = admin
    return _new
