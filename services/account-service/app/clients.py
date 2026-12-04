"""Outbound REST calls (customer-service). Tests swap TRANSPORT for httpx.MockTransport."""
import os

import httpx

from . import core

TRANSPORT: httpx.BaseTransport | None = None


def get_customer(user_id: str, identity: dict[str, str]) -> dict | None:
    """Customer summary dict if profile exists, None on 404, 502 UPSTREAM_UNAVAILABLE otherwise."""
    base = os.getenv("CUSTOMER_SERVICE_URL", "http://customer-service:8002").rstrip("/")
    resp = core.http_call("GET", f"{base}/internal/customers/by-user/{user_id}",
                          headers=identity, retry=True, transport=TRANSPORT)
    if resp.status_code == 200:
        return resp.json()
    if resp.status_code == 404:
        return None
    core.log_error("unexpected customer-service response", status=resp.status_code)
    raise core.ApiError(502, "UPSTREAM_UNAVAILABLE", "A dependent service is unavailable")
