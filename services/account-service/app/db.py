"""Postgres access (psycopg 3, no ORM). One connection per request.

`with connect() as conn:` commits on success, rolls back on exception, then closes.
"""
import os
import time

import psycopg
from psycopg.rows import dict_row

from . import core


def connect() -> psycopg.Connection:
    return psycopg.connect(os.environ.get("ACCOUNT_DB_URL", ""), row_factory=dict_row, connect_timeout=5)


def ping() -> bool:
    with connect() as conn:
        conn.execute("SELECT 1")
    return True


def wait_for_db(seconds: float = 30) -> None:
    """Retry the first connection for ~30 s; never crash startup (health reports 503)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            ping()
            return
        except Exception as exc:  # noqa: BLE001
            if time.monotonic() >= deadline:
                core.log_error("database not reachable at startup", reason=type(exc).__name__)
                return
            core.log_warn("waiting for database", reason=type(exc).__name__)
            time.sleep(2)
