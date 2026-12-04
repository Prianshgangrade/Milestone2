import os
import pathlib
import uuid

import httpx
import psycopg
import pytest

ADMIN_URL = os.environ.get("TEST_PG_ADMIN_URL", "postgresql://postgres@127.0.0.1:55433/postgres")
DB_NAME = f"account_service_test_{os.getpid()}"
TEST_URL = f"{ADMIN_URL.rsplit('/', 1)[0]}/{DB_NAME}"

with psycopg.connect(ADMIN_URL, autocommit=True) as _c:
    _c.execute(f"DROP DATABASE IF EXISTS {DB_NAME} WITH (FORCE)")
    _c.execute(f"CREATE DATABASE {DB_NAME}")
with psycopg.connect(TEST_URL, autocommit=True) as _c:
    _c.execute((pathlib.Path(__file__).parent.parent / "db" / "init.sql").read_text())

os.environ["ACCOUNT_DB_URL"] = TEST_URL
os.environ["CUSTOMER_SERVICE_URL"] = "http://customer-service:8002"
os.environ["INTERNAL_HTTP_BACKOFF_SECONDS"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import clients  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _drop_db():
    yield
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {DB_NAME} WITH (FORCE)")


@pytest.fixture(autouse=True)
def _clean():
    with psycopg.connect(TEST_URL, autocommit=True) as c:
        c.execute("TRUNCATE balance_movements, accounts")
    yield


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def customer_service(monkeypatch):
    """Fake customer-service: set .status (default 200) and .kyc_status (default VERIFIED)."""
    class Fake:
        status = 200
        kyc_status = "VERIFIED"
        paths: list[str] = []

    fake = Fake()
    fake.paths = []

    def handler(req: httpx.Request) -> httpx.Response:
        fake.paths.append(req.url.path)
        if fake.status == 200:
            return httpx.Response(200, json={"customer_id": str(uuid.uuid4()), "user_id": req.url.path.rsplit("/", 1)[1],
                                             "full_name": "Test", "kyc_status": fake.kyc_status})
        return httpx.Response(fake.status, json={"error": {"code": "CUSTOMER_NOT_FOUND", "message": "x",
                                                           "correlation_id": "x"}})

    monkeypatch.setattr(clients, "TRANSPORT", httpx.MockTransport(handler))
    return fake


def user_headers(uid: str | None = None) -> dict:
    return {"X-User-Id": uid or str(uuid.uuid4()), "X-User-Role": "CUSTOMER"}
