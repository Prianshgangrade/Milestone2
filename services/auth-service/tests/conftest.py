import os
import socket
from pathlib import Path

import psycopg
import pytest

ADMIN_URL = os.getenv("TEST_PG_ADMIN_URL", "postgresql://postgres@127.0.0.1:55433/postgres")
DB_NAME = f"auth_service_test_{os.getpid()}"
DB_URL = ADMIN_URL.rsplit("/", 1)[0] + "/" + DB_NAME

# Fake RabbitMQ port: a listening socket is enough for the TCP health check.
_mq = socket.socket()
_mq.bind(("127.0.0.1", 0))
_mq.listen(8)

os.environ.update({
    "SERVICE_NAME": "auth-service",
    "AUTH_DB_URL": DB_URL,
    "JWT_SECRET": "test-secret-0123456789abcdef0123456789",
    "JWT_ALGORITHM": "HS256",
    "JWT_EXPIRY_MINUTES": "60",
    "ADMIN_EMAIL": "Admin@Bank.Example",
    "ADMIN_PASSWORD": "Adm1n-Pass!",
    "RABBITMQ_URL": f"amqp://guest:guest@127.0.0.1:{_mq.getsockname()[1]}/",
})


def _admin_exec(sql: str) -> None:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(sql)


_admin_exec(f'DROP DATABASE IF EXISTS "{DB_NAME}"')
_admin_exec(f'CREATE DATABASE "{DB_NAME}"')
with psycopg.connect(DB_URL, autocommit=True) as _c:
    _c.execute((Path(__file__).parent.parent / "db" / "init.sql").read_text())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:  # runs lifespan (secret check + admin seed)
        yield c


@pytest.fixture(autouse=True)
def fake_publisher(monkeypatch):
    calls = []
    monkeypatch.setattr("app.events.publish_user_logged_in", lambda *a: calls.append(a))
    return calls


def pytest_sessionfinish(session, exitstatus):
    _mq.close()
    _admin_exec(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')
