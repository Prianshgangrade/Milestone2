"""transaction-service (:8004) - deposits, withdrawals, idempotent transfers, statements.

Contract: context/02 section 7. Tables: context/03 section 4. Flows: context/01 section 7.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import BackgroundTasks, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import AliasChoices, BaseModel, Field

from app import clients, db, events
from app.core import (ApiError, add_health, correlation_id_var, current_user, forward_identity,
                      install, log_info)

CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("10000000.00")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.wait_for_db()
    events.declare_on_startup()
    yield


app = FastAPI(title="transaction-service", lifespan=lifespan)
install(app)
add_health(app, {"database": lambda: db.ping(), "rabbitmq": lambda: events.ping()})


# ----------------------------------------------------------------------------- models / helpers
class MoneyIn(BaseModel):
    account_id: UUID
    amount: Decimal = Field(gt=0, le=MAX_AMOUNT, decimal_places=2)
    description: Optional[str] = Field(default=None, max_length=140)


class TransferIn(BaseModel):
    request_id: str = Field(validation_alias=AliasChoices("requestId", "request_id"),
                            pattern=r"^[A-Za-z0-9_-]{8,64}$")
    from_account_id: UUID
    to_account_number: str = Field(min_length=1, max_length=64)
    amount: Decimal = Field(gt=0, le=MAX_AMOUNT, decimal_places=2)
    description: Optional[str] = Field(default=None, max_length=140)


def money(value) -> float:
    return float(Decimal(str(value)).quantize(CENT))


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


def same_id(a, b) -> bool:
    return str(UUID(str(a))) == str(UUID(str(b)))


def owned_account(account_id: str, uid: str, headers: dict) -> dict:
    acct = clients.get_account(account_id, headers)  # 404 ACCOUNT_NOT_FOUND passes through
    if not same_id(acct["owner_user_id"], uid):
        raise ApiError(403, "FORBIDDEN_RESOURCE", "This account belongs to another user")
    return acct


def mask(number: str | None) -> str | None:
    return "BK******" + number[-4:] if number else None


# ----------------------------------------------------------------------------- deposit / withdraw
def _money_movement(body: MoneyIn, request: Request, tx_type: str, direction: str) -> dict:
    uid, _ = current_user(request)
    headers = forward_identity(request)
    acct = owned_account(str(body.account_id), uid, headers)
    amount = body.amount.quantize(CENT)
    tx_id = str(uuid.uuid4())
    with db.connect() as conn:  # write-ahead PENDING row, transaction_id = reference_id
        conn.execute("INSERT INTO transactions (transaction_id, account_id, owner_user_id, type, amount, "
                     "currency, status, description) VALUES (%s, %s, %s, %s, %s, %s, 'PENDING', %s)",
                     (tx_id, acct["account_id"], uid, tx_type, amount, acct.get("currency", "INR"),
                      body.description))
    try:
        res = clients.move(acct["account_id"], direction, amount, tx_id, headers)
    except ApiError as exc:
        if exc.status < 500:  # definite failure (e.g. 409 INSUFFICIENT_FUNDS): remove the PENDING row
            with db.connect() as conn:
                conn.execute("DELETE FROM transactions WHERE transaction_id = %s AND status = 'PENDING'",
                             (tx_id,))
        raise  # 502 leaves the row PENDING
    with db.connect() as conn:
        row = conn.execute("UPDATE transactions SET status = 'COMPLETED', balance_after = %s, ledger_seq = %s, "
                           "completed_at = now() WHERE transaction_id = %s RETURNING *",
                           (Decimal(str(res["balance_after"])), res["ledger_seq"], tx_id)).fetchone()
    log_info("transaction completed", type=tx_type, transaction_id=tx_id)
    return {"transaction_id": tx_id, "account_id": str(row["account_id"]), "type": tx_type,
            "amount": money(row["amount"]), "currency": row["currency"],
            "balance_after": money(row["balance_after"]), "description": row["description"],
            "created_at": iso(row["created_at"])}


@app.post("/transactions/deposit", status_code=201)
def deposit(body: MoneyIn, request: Request):
    return _money_movement(body, request, "DEPOSIT", "credit")


@app.post("/transactions/withdraw", status_code=201)
def withdraw(body: MoneyIn, request: Request):
    return _money_movement(body, request, "WITHDRAWAL", "debit")


# ----------------------------------------------------------------------------- transfer
def request_hash(from_account_id: str, to_account_number: str, amount: Decimal) -> str:
    canonical = json.dumps({"from_account_id": from_account_id, "to_account_number": to_account_number,
                            "amount": f"{amount:.2f}"}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _replay(key: dict) -> JSONResponse:
    body = dict(key["response_body"])
    body["idempotent_replay"] = True
    return JSONResponse(status_code=200, content=body)


def _read_key(request_id: str) -> dict | None:
    with db.connect() as conn:
        return conn.execute("SELECT * FROM idempotency_keys WHERE request_id = %s", (request_id,)).fetchone()


def _legs(request_id: str) -> tuple[dict, dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM transactions WHERE request_id = %s", (request_id,)).fetchall()
    by_type = {r["type"]: r for r in rows}
    return by_type["TRANSFER_OUT"], by_type["TRANSFER_IN"]


def _complete(request_id: str, out: dict, inn: dict, headers: dict, cid: str,
              bg: BackgroundTasks) -> JSONResponse:
    """Steps 5-7: atomic account-service transfer, mark legs COMPLETED, store response, publish.

    The idempotency key row is locked (FOR UPDATE) for the whole step, so only one request drives a
    PENDING key at a time; a concurrent request waits, then sees COMPLETED (replay) or the key gone.
    """
    mark = ("UPDATE transactions SET status = 'COMPLETED', balance_after = %s, ledger_seq = %s, "
            "completed_at = now() WHERE transaction_id = %s AND status = 'PENDING' RETURNING completed_at")
    error: ApiError | None = None
    with db.connect() as conn, conn.transaction():
        key = conn.execute("SELECT * FROM idempotency_keys WHERE request_id = %s FOR UPDATE",
                           (request_id,)).fetchone()
        if key is None:  # a concurrent request hit a definite failure and removed the key
            raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "requestId was rejected by a concurrent request")
        if key["status"] == "COMPLETED":  # a concurrent request already completed this key
            return _replay(key)
        try:
            res = clients.transfer(str(out["account_id"]), str(inn["account_id"]), out["amount"],
                                   str(out["transaction_id"]), headers)
        except ApiError as exc:
            error = exc
            if exc.status < 500:  # definite failure: delete PENDING legs first, then the key
                conn.execute("DELETE FROM transactions WHERE request_id = %s AND status = 'PENDING'",
                             (request_id,))
                conn.execute("DELETE FROM idempotency_keys WHERE request_id = %s AND status = 'PENDING'",
                             (request_id,))
        if error is None:
            body = {"transaction_id": str(out["transaction_id"]), "requestId": request_id,
                    "from_account_id": str(out["account_id"]), "to_account_id": str(inn["account_id"]),
                    "to_account_number": out["counterparty_account_number"], "amount": money(out["amount"]),
                    "currency": out["currency"], "from_balance_after": money(res["from"]["balance_after"]),
                    "status": "COMPLETED", "description": out["description"],
                    "created_at": iso(out["created_at"]), "idempotent_replay": False}
            done = conn.execute(mark, (Decimal(str(res["from"]["balance_after"])), res["from"]["ledger_seq"],
                                       out["transaction_id"])).fetchone()
            conn.execute(mark, (Decimal(str(res["to"]["balance_after"])), res["to"]["ledger_seq"],
                                inn["transaction_id"]))
            conn.execute("UPDATE idempotency_keys SET status = 'COMPLETED', response_status = 201, "
                         "response_body = %s, updated_at = now() WHERE request_id = %s",
                         (Jsonb(body), request_id))
    if error is not None:  # raised after the commit so the cleanup above is kept
        raise error
    payload = {"transaction_id": body["transaction_id"], "requestId": request_id,
               "from_user_id": str(out["owner_user_id"]), "to_user_id": str(inn["owner_user_id"]),
               "from_account_id": body["from_account_id"],
               "from_account_number": inn["counterparty_account_number"],
               "to_account_id": body["to_account_id"], "to_account_number": body["to_account_number"],
               "amount": body["amount"], "currency": body["currency"],
               "completed_at": iso(done["completed_at"]) if done else None}
    bg.add_task(events.publish_event, "transfer.completed", payload, cid)
    log_info("transfer completed", transaction_id=body["transaction_id"])
    return JSONResponse(status_code=201, content=body)


def _existing(request_id: str, uid: str, rhash: str, headers: dict, cid: str,
              bg: BackgroundTasks) -> JSONResponse | None:
    key = _read_key(request_id)
    if key is None:
        return None
    if not same_id(key["user_id"], uid) or key["request_hash"] != rhash:
        raise ApiError(409, "IDEMPOTENCY_KEY_REUSED",
                       "requestId was already used with different parameters")
    if key["status"] == "COMPLETED":
        return _replay(key)
    out, inn = _legs(request_id)  # PENDING: resume with the SAME reference_id
    return _complete(request_id, out, inn, headers, cid, bg)


@app.post("/transactions/transfer", status_code=201)
def transfer(body: TransferIn, request: Request, bg: BackgroundTasks):
    uid, _ = current_user(request)
    headers = forward_identity(request)
    cid = correlation_id_var.get()
    amount = body.amount.quantize(CENT)
    rid = body.request_id
    rhash = request_hash(str(body.from_account_id), body.to_account_number, amount)

    existing = _existing(rid, uid, rhash, headers, cid, bg)
    if existing is not None:
        return existing

    src = owned_account(str(body.from_account_id), uid, headers)
    dst = clients.get_account_by_number(body.to_account_number, headers)
    if same_id(src["account_id"], dst["account_id"]):
        raise ApiError(400, "SAME_ACCOUNT_TRANSFER", "Source and destination accounts must differ")

    currency = src.get("currency", "INR")
    leg = ("INSERT INTO transactions (transaction_id, account_id, owner_user_id, type, amount, currency, "
           "status, request_id, counterparty_account_id, counterparty_account_number, description) "
           "VALUES (%s, %s, %s, %s, %s, %s, 'PENDING', %s, %s, %s, %s)")
    try:
        with db.connect() as conn, conn.transaction():
            conn.execute("INSERT INTO idempotency_keys (request_id, user_id, request_hash, status) "
                         "VALUES (%s, %s, %s, 'PENDING')", (rid, uid, rhash))
            conn.execute(leg, (str(uuid.uuid4()), src["account_id"], uid, "TRANSFER_OUT", amount, currency,
                               rid, dst["account_id"], dst["account_number"], body.description))
            conn.execute(leg, (str(uuid.uuid4()), dst["account_id"], dst["owner_user_id"], "TRANSFER_IN",
                               amount, currency, rid, src["account_id"], src["account_number"],
                               body.description))
    except UniqueViolation:  # concurrent request with the same requestId won the insert
        existing = _existing(rid, uid, rhash, headers, cid, bg)
        if existing is not None:
            return existing
        raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "requestId is already being processed")

    out, inn = _legs(rid)
    return _complete(rid, out, inn, headers, cid, bg)


# ----------------------------------------------------------------------------- statement
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


def _parse_date(value: str | None, name: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", f"{name}: invalid date, expected YYYY-MM-DD") from exc


@app.get("/accounts/{account_id}/statement")
def statement(account_id: UUID, request: Request,
              from_: Optional[str] = Query(default=None, alias="from", pattern=DATE_PATTERN),
              to: Optional[str] = Query(default=None, pattern=DATE_PATTERN),
              limit: int = Query(default=100, ge=1, le=200)):
    uid, _ = current_user(request)
    d_from, d_to = _parse_date(from_, "from"), _parse_date(to, "to")
    if d_from and d_to and d_from > d_to:
        raise ApiError(400, "INVALID_DATE_RANGE", "from must be on or before to")
    acct = owned_account(str(account_id), uid, forward_identity(request))

    sql = "SELECT * FROM transactions WHERE account_id = %s AND status = 'COMPLETED'"
    params: list = [str(account_id)]
    if d_from:
        sql += " AND completed_at >= %s"
        params.append(datetime.combine(d_from, time.min, tzinfo=timezone.utc))
    if d_to:
        sql += " AND completed_at < %s"
        params.append(datetime.combine(d_to + timedelta(days=1), time.min, tzinfo=timezone.utc))
    sql += " ORDER BY ledger_seq DESC LIMIT %s"
    params.append(limit)
    with db.connect() as conn:
        rows = conn.execute(sql, params).fetchall()

    items = [{"transaction_id": str(r["transaction_id"]), "date": iso(r["completed_at"]), "type": r["type"],
              "direction": "CREDIT" if r["type"] in ("DEPOSIT", "TRANSFER_IN") else "DEBIT",
              "amount": money(r["amount"]), "running_balance": money(r["balance_after"]),
              "description": r["description"],
              "counterparty_account_number": mask(r["counterparty_account_number"])} for r in rows]
    return {"account_id": str(account_id), "account_number": acct["account_number"],
            "currency": acct.get("currency", "INR"), "from": from_, "to": to,
            "count": len(items), "items": items}
