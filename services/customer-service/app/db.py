"""Tiny psycopg 3 helpers: one connection per request, startup wait, health ping."""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from app.core import log_info, log_warn


def _url() -> str:
    return os.environ["CUSTOMER_DB_URL"]


@contextmanager
def connect() -> Iterator[psycopg.Connection]:
    """Commit on success, roll back on error, always close."""
    with psycopg.connect(_url(), row_factory=dict_row, connect_timeout=5) as conn:
        yield conn


def ping() -> bool:
    with connect() as conn:
        conn.execute("SELECT 1")
    return True


def wait_for_db(seconds: float = 30.0) -> None:
    """Retry the first connection for ~30 s; never crash startup if the DB stays down."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            ping()
            log_info("database connected")
            return
        except Exception as exc:  # noqa: BLE001
            if time.monotonic() >= deadline:
                log_warn("database unavailable at startup", reason=type(exc).__name__)
                return
            time.sleep(1)
