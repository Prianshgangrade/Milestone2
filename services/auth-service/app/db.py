"""Postgres access (auth-db): one short-lived connection per request."""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from app.core import log_warn


@contextmanager
def connect() -> Iterator[psycopg.Connection]:
    """Commits on success, rolls back on exception, always closes."""
    with psycopg.connect(os.environ["AUTH_DB_URL"], row_factory=dict_row, connect_timeout=3) as conn:
        yield conn


def ping() -> bool:
    with connect() as conn:
        conn.execute("SELECT 1")
    return True


def wait_for_db(seconds: float = 30.0) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        try:
            return ping()
        except Exception as exc:  # noqa: BLE001
            if time.monotonic() >= deadline:
                return False
            log_warn("database not ready, retrying", reason=type(exc).__name__)
            time.sleep(1)
