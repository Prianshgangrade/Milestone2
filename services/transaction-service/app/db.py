"""Postgres access (psycopg 3, no ORM): one autocommit connection per request."""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from app.core import log_info, log_warn


def _url() -> str:
    return os.environ.get("TRANSACTION_DB_URL", "")


@contextmanager
def connect() -> Iterator[psycopg.Connection]:
    """Autocommit connection; wrap multi-statement work in `with conn.transaction():`."""
    with psycopg.connect(_url(), row_factory=dict_row, autocommit=True, connect_timeout=5) as conn:
        yield conn


def ping() -> bool:
    with connect() as conn:
        conn.execute("SELECT 1")
    return True


def wait_for_db(seconds: float = 30.0) -> None:
    """Retry the first connection for ~30 s; never raise (health reports 503 instead)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            ping()
            log_info("database connected")
            return
        except Exception:  # noqa: BLE001
            if time.monotonic() >= deadline:
                log_warn("database not reachable at startup")
                return
            time.sleep(2)
