"""customer-service (:8002) - customer profiles (context/02 section 5, context/03 section 2)."""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from typing import Literal

import psycopg
from fastapi import Depends, FastAPI, Query
from pydantic import BaseModel, Field, field_validator

from app import core, db
from app.core import ApiError, current_user, log_info, require_admin


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.wait_for_db()
    yield


app = FastAPI(title="customer-service", lifespan=lifespan)
core.install(app)
core.add_health(app, {"database": db.ping})

_COLUMNS = "customer_id, user_id, full_name, date_of_birth, phone, address, kyc_status, created_at"


class CustomerCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    date_of_birth: date
    phone: str = Field(min_length=7, max_length=20)
    address: str = Field(min_length=1, max_length=300)

    @field_validator("date_of_birth")
    @classmethod
    def _past(cls, v: date) -> date:
        if v >= datetime.now(timezone.utc).date():
            raise ValueError("must be a past date")
        return v


class KycDecision(BaseModel):
    status: Literal["VERIFIED", "REJECTED"]


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _customer(row: dict) -> dict:
    return {
        "customer_id": str(row["customer_id"]),
        "user_id": str(row["user_id"]),
        "full_name": row["full_name"],
        "date_of_birth": row["date_of_birth"].isoformat(),
        "phone": row["phone"],
        "address": row["address"],
        "kyc_status": row["kyc_status"],
        "created_at": _iso(row["created_at"]),
    }


def _not_found() -> ApiError:
    return ApiError(404, "CUSTOMER_NOT_FOUND", "Customer profile not found")


@app.post("/customers", status_code=201)
def create_customer(body: CustomerCreate, user: tuple[str, str] = Depends(current_user)):
    user_id = user[0]
    try:
        with db.connect() as conn:
            row = conn.execute(
                f"INSERT INTO customers (user_id, full_name, date_of_birth, phone, address, kyc_status) "
                f"VALUES (%s, %s, %s, %s, %s, 'PENDING') RETURNING {_COLUMNS}",
                (user_id, body.full_name, body.date_of_birth, body.phone, body.address),
            ).fetchone()
    except psycopg.errors.UniqueViolation as exc:
        with db.connect() as conn:
            existing = conn.execute(f"SELECT {_COLUMNS} FROM customers WHERE user_id = %s", (user_id,)).fetchone()
            if existing and existing["kyc_status"] == "REJECTED":
                row = conn.execute(
                    f"UPDATE customers SET full_name = %s, date_of_birth = %s, phone = %s, address = %s, "
                    f"kyc_status = 'PENDING', updated_at = now() WHERE user_id = %s RETURNING {_COLUMNS}",
                    (body.full_name, body.date_of_birth, body.phone, body.address, user_id),
                ).fetchone()
                log_info("customer kyc resubmitted", customer_id=str(row["customer_id"]))
                return _customer(row)
        raise ApiError(409, "PROFILE_ALREADY_EXISTS", "A customer profile already exists for this user") from exc
    log_info("customer created", customer_id=str(row["customer_id"]), kyc_status="PENDING")
    return _customer(row)


@app.get("/customers")
def list_customers(
    _: tuple[str, str] = Depends(require_admin),
    status: Literal["PENDING", "VERIFIED", "REJECTED"] | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    where = "WHERE kyc_status = %s" if status else ""
    params: list = [status] if status else []
    with db.connect() as conn:
        total = conn.execute(f"SELECT count(*) AS n FROM customers {where}", params).fetchone()["n"]
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM customers {where} ORDER BY created_at DESC, customer_id DESC LIMIT %s OFFSET %s",
            [*params, limit, offset],
        ).fetchall()
    return {"items": [_customer(r) for r in rows], "total": total}


@app.post("/customers/{customer_id}/kyc")
def update_kyc(customer_id: uuid.UUID, body: KycDecision, _: tuple[str, str] = Depends(require_admin)):
    with db.connect() as conn:
        row = conn.execute(
            f"UPDATE customers SET kyc_status = %s, updated_at = now() WHERE customer_id = %s RETURNING {_COLUMNS}",
            (body.status, customer_id),
        ).fetchone()
    if not row:
        raise _not_found()
    log_info("kyc status updated", customer_id=str(customer_id), kyc_status=body.status)
    return _customer(row)


@app.get("/customers/me")
def get_me(user: tuple[str, str] = Depends(current_user)):
    with db.connect() as conn:
        row = conn.execute(f"SELECT {_COLUMNS} FROM customers WHERE user_id = %s", (user[0],)).fetchone()
    if not row:
        raise _not_found()
    return _customer(row)


@app.get("/internal/customers/by-user/{user_id}")
def get_by_user(user_id: uuid.UUID):
    with db.connect() as conn:
        row = conn.execute(
            "SELECT customer_id, user_id, full_name, kyc_status FROM customers WHERE user_id = %s",
            (user_id,),
        ).fetchone()
    if not row:
        raise _not_found()
    return {
        "customer_id": str(row["customer_id"]),
        "user_id": str(row["user_id"]),
        "full_name": row["full_name"],
        "kyc_status": row["kyc_status"],
    }
