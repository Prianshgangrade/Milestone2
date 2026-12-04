"""account-service (:8003) - context/02 section 6."""
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Query, Request

from . import clients, core, db, ledger
from .core import ApiError
from .models import (MoneyJSON, MovementIn, OpenAccountIn, TransferIn, account_internal,
                     account_public)


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.wait_for_db()
    yield


app = FastAPI(title="account-service", lifespan=lifespan)
core.install(app)
core.add_health(app, {"database": lambda: db.ping()})


def _get_account(conn, account_id) -> dict:
    row = conn.execute("SELECT * FROM accounts WHERE account_id = %s", (account_id,)).fetchone()
    if row is None:
        raise ApiError(404, "ACCOUNT_NOT_FOUND", "Account not found")
    return row


# ----------------------------------------------------------------------------- public (via gateway)
@app.post("/accounts", status_code=201)
def open_account(body: OpenAccountIn, request: Request, user: tuple[str, str] = Depends(core.current_user)):
    uid = user[0]
    customer = clients.get_customer(uid, core.forward_identity(request))
    if customer is None:
        raise ApiError(409, "CUSTOMER_PROFILE_REQUIRED", "Create a customer profile before opening an account")
    kyc_status = customer.get("kyc_status", "PENDING")
    if kyc_status != "VERIFIED":
        raise ApiError(
            409,
            "KYC_NOT_VERIFIED",
            f"Your KYC status is {kyc_status}. An administrator must verify your profile before opening an account.",
        )
    with db.connect() as conn:
        row = conn.execute("INSERT INTO accounts (owner_user_id, account_type) VALUES (%s, %s) RETURNING *",
                           (uid, body.account_type)).fetchone()
    core.log_info("account opened", account_id=str(row["account_id"]))
    return MoneyJSON(account_public(row), status_code=201)


@app.get("/accounts")
def list_accounts(user: tuple[str, str] = Depends(core.current_user),
                  limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    uid = user[0]
    with db.connect() as conn:
        total = conn.execute("SELECT count(*) AS n FROM accounts WHERE owner_user_id = %s", (uid,)).fetchone()["n"]
        rows = conn.execute("SELECT * FROM accounts WHERE owner_user_id = %s "
                            "ORDER BY created_at DESC, account_number DESC LIMIT %s OFFSET %s",
                            (uid, limit, offset)).fetchall()
    return MoneyJSON({"items": [account_public(r) for r in rows], "total": total})


@app.get("/accounts/{account_id}")
def get_account(account_id: uuid.UUID, user: tuple[str, str] = Depends(core.current_user)):
    with db.connect() as conn:
        row = _get_account(conn, account_id)
    if str(row["owner_user_id"]) != user[0]:
        raise ApiError(403, "FORBIDDEN_RESOURCE", "You do not have access to this account")
    return MoneyJSON(account_public(row))


# ----------------------------------------------------------------------------- internal (never routed)
@app.get("/internal/accounts/by-number/{account_number}")
def internal_by_number(account_number: str):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE account_number = %s", (account_number,)).fetchone()
    if row is None:
        raise ApiError(404, "ACCOUNT_NOT_FOUND", "Account not found")
    return MoneyJSON(account_internal(row))


@app.get("/internal/accounts/{account_id}")
def internal_get(account_id: uuid.UUID):
    with db.connect() as conn:
        row = _get_account(conn, account_id)
    return MoneyJSON(account_internal(row))


@app.post("/internal/accounts/transfer")
def internal_transfer(body: TransferIn):
    return MoneyJSON(ledger.transfer(body.from_account_id, body.to_account_id, body.amount, body.reference_id))


@app.post("/internal/accounts/{account_id}/debit")
def internal_debit(account_id: uuid.UUID, body: MovementIn):
    return MoneyJSON(ledger.apply_movement(account_id, "DEBIT", body.amount, body.reference_id))


@app.post("/internal/accounts/{account_id}/credit")
def internal_credit(account_id: uuid.UUID, body: MovementIn):
    return MoneyJSON(ledger.apply_movement(account_id, "CREDIT", body.amount, body.reference_id))
