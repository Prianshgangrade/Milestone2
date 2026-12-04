import os
import pathlib

import psycopg
import pytest

ADMIN_URL = os.getenv("TEST_PG_ADMIN_URL", "postgresql://postgres@127.0.0.1:55433/postgres")
DB_NAME = f"customer_service_test_{os.getpid()}"
_base = ADMIN_URL.rsplit("/", 1)[0]
os.environ["CUSTOMER_DB_URL"] = f"{_base}/{DB_NAME}"
os.environ["SERVICE_NAME"] = "customer-service"


def _admin(sql: str) -> None:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(sql)


@pytest.fixture(scope="session", autouse=True)
def database():
    _admin(f'DROP DATABASE IF EXISTS "{DB_NAME}"')
    _admin(f'CREATE DATABASE "{DB_NAME}"')
    init_sql = (pathlib.Path(__file__).parent.parent / "db" / "init.sql").read_text()
    with psycopg.connect(os.environ["CUSTOMER_DB_URL"], autocommit=True) as conn:
        conn.execute(init_sql)
    yield
    _admin(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')


@pytest.fixture()
def client(database):
    from fastapi.testclient import TestClient

    from app.main import app

    with psycopg.connect(os.environ["CUSTOMER_DB_URL"], autocommit=True) as conn:
        conn.execute("TRUNCATE customers")
    with TestClient(app) as c:
        yield c
