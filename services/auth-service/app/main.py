"""auth-service (:8001) - register, login, validate (context/02 section 4)."""
from __future__ import annotations

import os
import socket
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import urlparse

import jwt
import psycopg
from fastapi import BackgroundTasks, FastAPI
from pydantic import BaseModel, EmailStr, Field, field_validator

from app import core, db, events, security
from app.core import ApiError, correlation_id_var, log_error, log_info, log_warn


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def seed_admin() -> None:
    email = os.getenv("ADMIN_EMAIL", "").strip().lower()
    password = os.getenv("ADMIN_PASSWORD", "")
    if not email or not password or security.is_placeholder(email) or security.is_placeholder(password):
        log_warn("ADMIN_EMAIL/ADMIN_PASSWORD not set; admin seed skipped")
        return
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM users WHERE lower(email) = %s", (email,)).fetchone():
            return
        conn.execute("INSERT INTO users (email, password_hash, role) VALUES (%s, %s, 'ADMIN')",
                     (email, security.hash_password(password)))
    log_info("admin user seeded")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        security.require_secret()
    except RuntimeError as exc:
        log_error(str(exc))
        raise
    if db.wait_for_db():
        seed_admin()
    else:
        log_error("database unreachable at startup; admin seed skipped")
    yield


app = FastAPI(title="auth-service", lifespan=lifespan)
core.install(app)


def rabbitmq_ok() -> bool:
    u = urlparse(os.getenv("RABBITMQ_URL", ""))
    if not u.hostname:
        return False
    with socket.create_connection((u.hostname, u.port or 5672), timeout=1):
        return True


core.add_health(app, {"database": db.ping, "rabbitmq": rabbitmq_ok})


# ----------------------------------------------------------------------------- models
class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        if len(v) > 254:
            raise ValueError("must be at most 254 characters")
        return v.lower()


class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=200)


class ValidateRequest(BaseModel):
    token: str


# ----------------------------------------------------------------------------- routes
@app.post("/auth/register", status_code=201)
def register(body: RegisterRequest):
    pw_hash = security.hash_password(body.password)
    try:
        with db.connect() as conn:
            row = conn.execute(
                "INSERT INTO users (email, password_hash, role) VALUES (%s, %s, 'CUSTOMER') "
                "RETURNING user_id, email, role, created_at", (body.email, pw_hash)).fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise ApiError(409, "EMAIL_ALREADY_REGISTERED", "Email is already registered") from exc
    log_info("user registered", user_id=str(row["user_id"]))
    return {"user_id": str(row["user_id"]), "email": row["email"], "role": row["role"],
            "created_at": iso(row["created_at"])}


@app.post("/auth/login")
def login(body: LoginRequest, background: BackgroundTasks):
    invalid = ApiError(401, "INVALID_CREDENTIALS", "Invalid email or password")
    with db.connect() as conn:
        user = conn.execute("SELECT user_id, email, role, password_hash, is_active FROM users "
                            "WHERE lower(email) = %s", (body.email.strip().lower(),)).fetchone()
        if not user or not user["is_active"] or not security.verify_password(body.password, user["password_hash"]):
            raise invalid
        logged_in_at = conn.execute("UPDATE users SET last_login_at = now() WHERE user_id = %s "
                                    "RETURNING last_login_at", (user["user_id"],)).fetchone()["last_login_at"]
    user_id = str(user["user_id"])
    token = security.create_token(user_id, user["role"], user["email"])
    background.add_task(events.publish_user_logged_in, user_id, iso(logged_in_at), correlation_id_var.get())
    log_info("user logged in", user_id=user_id)
    return {"access_token": token, "token_type": "Bearer", "expires_in": security.expiry_minutes() * 60,
            "user": {"user_id": user_id, "email": user["email"], "role": user["role"]}}


@app.post("/auth/validate")
def validate(body: ValidateRequest):
    invalid = ApiError(401, "INVALID_TOKEN", "Invalid token")
    try:
        claims = security.decode_token(body.token)
        user_id = str(uuid.UUID(str(claims["sub"])))
    except jwt.ExpiredSignatureError as exc:
        raise ApiError(401, "TOKEN_EXPIRED", "Token has expired") from exc
    except (jwt.InvalidTokenError, ValueError) as exc:
        raise invalid from exc
    with db.connect() as conn:
        user = conn.execute("SELECT user_id, email, role, is_active FROM users WHERE user_id = %s",
                            (user_id,)).fetchone()
    if not user or not user["is_active"]:
        raise invalid
    return {"valid": True, "user_id": user_id, "email": user["email"], "role": user["role"],
            "expires_at": iso(datetime.fromtimestamp(claims["exp"], timezone.utc))}
