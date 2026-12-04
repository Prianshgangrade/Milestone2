"""Outbound REST to account-service internal endpoints (context/02 section 6)."""
from __future__ import annotations

import os
from decimal import Decimal
from urllib.parse import quote

import httpx

from app.core import ApiError, http_call

TRANSPORT: httpx.BaseTransport | None = None  # tests swap in httpx.MockTransport


def _base() -> str:
    return os.getenv("ACCOUNT_SERVICE_URL", "http://account-service:8003").rstrip("/")


def _result(resp: httpx.Response) -> dict:
    if resp.status_code < 300:
        return resp.json()
    if resp.status_code < 500:
        try:
            err = resp.json()["error"]
            code, message = err["code"], err["message"]
        except Exception:  # noqa: BLE001
            code, message = ("ACCOUNT_NOT_FOUND", "Account not found") if resp.status_code == 404 \
                else ("BAD_REQUEST", "Request rejected by account-service")
        raise ApiError(resp.status_code, code, message)
    raise ApiError(502, "UPSTREAM_UNAVAILABLE", "A dependent service is unavailable")


def _call(method: str, path: str, headers: dict, body: dict | None = None) -> dict:
    return _result(http_call(method, _base() + path, json_body=body, headers=headers,
                             retry=True, transport=TRANSPORT))


def get_account(account_id: str, headers: dict) -> dict:
    return _call("GET", f"/internal/accounts/{account_id}", headers)


def get_account_by_number(account_number: str, headers: dict) -> dict:
    return _call("GET", f"/internal/accounts/by-number/{quote(account_number, safe='')}", headers)


def move(account_id: str, direction: str, amount: Decimal, reference_id: str, headers: dict) -> dict:
    """direction: 'credit' or 'debit'. Idempotent on reference_id, so retries are safe."""
    return _call("POST", f"/internal/accounts/{account_id}/{direction}", headers,
                 {"amount": float(amount), "reference_id": reference_id})


def transfer(from_account_id: str, to_account_id: str, amount: Decimal, reference_id: str,
             headers: dict) -> dict:
    return _call("POST", "/internal/accounts/transfer", headers,
                 {"from_account_id": from_account_id, "to_account_id": to_account_id,
                  "amount": float(amount), "reference_id": reference_id})
