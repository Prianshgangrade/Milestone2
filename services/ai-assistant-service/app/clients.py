"""Outbound REST: account-service, transaction-service, document-service (01 section 4).

TRANSPORT is swapped for httpx.MockTransport in tests.
"""
from __future__ import annotations

import os

import httpx

from app.core import ApiError, http_call

TRANSPORT: httpx.BaseTransport | None = None


def _url(var: str, default: str) -> str:
    return os.getenv(var, default).rstrip("/")


def _unavailable() -> ApiError:
    return ApiError(502, "UPSTREAM_UNAVAILABLE", "A dependent service is unavailable")


def get_account(account_id: str) -> dict | None:
    """GET account-service /internal/accounts/{id}; None when 404."""
    r = http_call("GET", f"{_url('ACCOUNT_SERVICE_URL', 'http://account-service:8003')}/internal/accounts/{account_id}",
                  transport=TRANSPORT)
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise _unavailable()
    return r.json()


def get_statement(account_id: str, limit: int, identity: dict[str, str]) -> httpx.Response:
    """GET transaction-service /accounts/{id}/statement?limit= with forwarded user headers."""
    return http_call("GET", f"{_url('TRANSACTION_SERVICE_URL', 'http://transaction-service:8004')}"
                            f"/accounts/{account_id}/statement",
                     params={"limit": limit}, headers=identity, transport=TRANSPORT)


def list_documents(identity: dict[str, str]) -> list[dict]:
    r = http_call("GET", f"{_url('DOCUMENT_SERVICE_URL', 'http://document-service:8006')}/documents",
                  headers=identity, transport=TRANSPORT)
    if r.status_code != 200:
        raise _unavailable()
    return r.json().get("items", [])


def get_document(name: str, identity: dict[str, str]) -> bytes:
    r = http_call("GET", f"{_url('DOCUMENT_SERVICE_URL', 'http://document-service:8006')}/documents/{name}",
                  headers=identity, transport=TRANSPORT)
    if r.status_code == 404:
        raise ApiError(404, "DOCUMENT_NOT_FOUND", f"Document not found: {name}")
    if r.status_code != 200:
        raise _unavailable()
    return r.content
