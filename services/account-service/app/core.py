"""Service core - copied VERBATIM into every Python service as app/core.py.

Provides: structured JSON errors, X-Correlation-ID middleware, JSON log lines,
identity helpers (X-User-Id / X-User-Role), retrying internal HTTP client, health route.
Behaviour is defined in context/01-architecture.md and context/02-api-contracts.md.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

SERVICE_NAME = os.getenv("SERVICE_NAME", "service")
_CID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")
user_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("user_id", default=None)


# ----------------------------------------------------------------------------- logging
class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "service": SERVICE_NAME,
            "correlation_id": correlation_id_var.get(),
            "message": record.getMessage(),
        }
        uid = user_id_var.get()
        if uid:
            line["user_id"] = uid
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            line.update(extra)
        if record.exc_info:
            line["exception"] = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
        return json.dumps(line, default=str)


def get_logger() -> logging.Logger:
    log = logging.getLogger(SERVICE_NAME)
    if not log.handlers:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(_JsonFormatter())
        log.addHandler(h)
        log.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
        log.propagate = False
        # uvicorn server lines and pika warnings also go out as JSON (one object per line).
        for name, level in (("uvicorn", None), ("pika", "WARNING")):
            other = logging.getLogger(name)
            other.handlers = [h]
            other.propagate = False
            if level:
                other.setLevel(level)
    return log


logger = get_logger()


def log_info(message: str, **fields: Any) -> None:
    logger.info(message, extra={"fields": fields})


def log_warn(message: str, **fields: Any) -> None:
    logger.warning(message, extra={"fields": fields})


def log_error(message: str, **fields: Any) -> None:
    logger.error(message, extra={"fields": fields})


# ----------------------------------------------------------------------------- errors
class ApiError(Exception):
    """Raise anywhere -> {"error": {"code", "message", "correlation_id"}} with this status."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def error_response(status: int, code: str, message: str) -> JSONResponse:
    cid = correlation_id_var.get()
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message, "correlation_id": cid}},
                        headers={"X-Correlation-ID": cid})


def _first_validation_message(exc: RequestValidationError) -> tuple[int, str, str]:
    errs = exc.errors()
    if errs and errs[0].get("type") in ("json_invalid", "json_type"):
        return 400, "BAD_REQUEST", "Malformed JSON body"
    if errs and tuple(errs[0].get("loc", ())) == ("body",) and errs[0].get("type") in (
            "model_attributes_type", "dict_type", "model_type"):
        return 400, "BAD_REQUEST", "Request body must be a JSON object"
    if not errs:
        return 422, "VALIDATION_ERROR", "Invalid request"
    e = errs[0]
    loc = [str(p) for p in e.get("loc", []) if p not in ("body", "query", "path", "header")]
    field = ".".join(loc) or "request"
    msg = str(e.get("msg", "invalid")).removeprefix("Value error, ")
    return 422, "VALIDATION_ERROR", f"{field}: {msg}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def install(app: FastAPI) -> None:
    """Attach correlation-ID middleware, access logging and the uniform error handlers."""

    @app.middleware("http")
    async def _correlation(request: Request, call_next: Callable):
        incoming = request.headers.get("x-correlation-id", "")
        cid = incoming if _CID_RE.match(incoming) else str(uuid.uuid4())
        tok = correlation_id_var.set(cid)
        utok = user_id_var.set(request.headers.get("x-user-id"))
        start = time.perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception:  # noqa: BLE001 - last-resort handler, never leak details
                logger.exception("unhandled error")
                response = error_response(500, "INTERNAL_ERROR", "Internal server error")
            response.headers["X-Correlation-ID"] = cid
            if request.url.path != "/health":
                log_info("request", method=request.method, path=request.url.path,
                         status=response.status_code, duration_ms=round((time.perf_counter() - start) * 1000))
            return response
        finally:
            correlation_id_var.reset(tok)
            user_id_var.reset(utok)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return error_response(*_first_validation_message(exc))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        if exc.status_code in (404, 405):
            return error_response(404, "ROUTE_NOT_FOUND", "Route not found")
        return error_response(exc.status_code, "BAD_REQUEST", str(exc.detail))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        logger.exception("unhandled error")
        return error_response(500, "INTERNAL_ERROR", "Internal server error")


# ----------------------------------------------------------------------------- identity
def current_user(request: Request) -> tuple[str, str]:
    """(user_id, role) from gateway-injected headers; 401 if missing."""
    uid = request.headers.get("x-user-id")
    role = request.headers.get("x-user-role")
    if not uid or role not in ("CUSTOMER", "ADMIN"):
        raise ApiError(401, "UNAUTHORIZED", "Authentication required")
    try:
        uuid.UUID(uid)
    except ValueError as exc:
        raise ApiError(401, "UNAUTHORIZED", "Authentication required") from exc
    return uid, role


def require_admin(request: Request) -> tuple[str, str]:
    uid, role = current_user(request)
    if role != "ADMIN":
        raise ApiError(403, "FORBIDDEN_ROLE", "This action requires the ADMIN role")
    return uid, role


def forward_identity(request: Request) -> dict[str, str]:
    """Headers to forward when calling another service on behalf of the caller."""
    return {k: v for k, v in (("X-User-Id", request.headers.get("x-user-id")),
                              ("X-User-Role", request.headers.get("x-user-role"))) if v}


# ----------------------------------------------------------------------------- internal HTTP
_RETRY_STATUS = {502, 503, 504}


def http_call(method: str, url: str, *, json_body: Any = None, params: dict | None = None,
              headers: dict | None = None, retry: bool = True, timeout: float | None = None,
              transport: httpx.BaseTransport | None = None) -> httpx.Response:
    """Inter-service REST with timeout + retries (context/01 section 4).

    Retries connect errors, timeouts and 502/503/504 only when retry=True (GETs and
    idempotent POSTs). Never retries 4xx. Exhausted -> ApiError(502, UPSTREAM_UNAVAILABLE).
    Returns the response for any other status so callers can map 4xx themselves.
    """
    timeout = timeout or float(os.getenv("INTERNAL_HTTP_TIMEOUT_SECONDS", "5"))
    retries = int(os.getenv("INTERNAL_HTTP_MAX_RETRIES", "2")) if retry else 0
    backoff = float(os.getenv("INTERNAL_HTTP_BACKOFF_SECONDS", "0.3"))
    hdrs = {"X-Correlation-ID": correlation_id_var.get(), **(headers or {})}
    last: str = ""
    for attempt in range(retries + 1):
        try:
            with httpx.Client(timeout=timeout, transport=transport) as client:
                resp = client.request(method, url, json=json_body, params=params, headers=hdrs)
            if resp.status_code in _RETRY_STATUS and attempt < retries:
                last = f"status {resp.status_code}"
            elif resp.status_code in _RETRY_STATUS:
                raise ApiError(502, "UPSTREAM_UNAVAILABLE", "A dependent service is unavailable")
            else:
                return resp
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last = type(exc).__name__
            if attempt >= retries:
                log_error("upstream call failed", url=url, method=method, reason=last)
                raise ApiError(502, "UPSTREAM_UNAVAILABLE", "A dependent service is unavailable") from exc
        log_warn("upstream retry", url=url, method=method, attempt=attempt + 1, reason=last)
        time.sleep(backoff * (2 ** attempt))
    raise ApiError(502, "UPSTREAM_UNAVAILABLE", "A dependent service is unavailable")


# ----------------------------------------------------------------------------- health
def add_health(app: FastAPI, checks: dict[str, Callable[[], bool]] | None = None) -> None:
    """GET /health: 200 ok, or 503 degraded if any LOCAL dependency check fails/raises."""

    @app.get("/health", include_in_schema=False)
    def _health():
        results: dict[str, str] = {}
        for name, fn in (checks or {}).items():
            try:
                results[name] = "ok" if fn() else "down"
            except Exception:  # noqa: BLE001
                results[name] = "down"
        if any(v == "down" for v in results.values()):
            return JSONResponse(status_code=503,
                                content={"status": "degraded", "service": SERVICE_NAME, "checks": results})
        return {"status": "ok", "service": SERVICE_NAME, "time": now_iso()}
