"""Password hashing (bcrypt) and JWT (HS256) helpers."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt


def is_placeholder(value: str) -> bool:
    v = value.strip()
    return v.startswith("<") and v.endswith(">")


def jwt_secret() -> str:
    return os.getenv("JWT_SECRET", "").strip()


def jwt_algorithm() -> str:
    return os.getenv("JWT_ALGORITHM") or "HS256"


def expiry_minutes() -> int:
    return int(os.getenv("JWT_EXPIRY_MINUTES") or "60")


def require_secret() -> None:
    """Refuse to start without a real JWT_SECRET."""
    s = jwt_secret()
    if not s or is_placeholder(s):
        raise RuntimeError("JWT_SECRET is missing, empty or still a <...> placeholder - "
                           "set it in .env (e.g. openssl rand -hex 32)")


def _pw_bytes(password: str) -> bytes:
    return password.encode("utf-8")[:72]  # bcrypt uses at most 72 bytes


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_pw_bytes(password), bcrypt.gensalt()).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(_pw_bytes(password), password_hash.encode("ascii"))
    except ValueError:
        return False


def create_token(user_id: str, role: str, email: str) -> str:
    now = datetime.now(timezone.utc)
    claims = {"sub": user_id, "role": role, "email": email,
              "iat": int(now.timestamp()),
              "exp": int((now + timedelta(minutes=expiry_minutes())).timestamp())}
    return jwt.encode(claims, jwt_secret(), algorithm=jwt_algorithm())


def decode_token(token: str) -> dict:
    """Raises jwt.ExpiredSignatureError or jwt.InvalidTokenError."""
    return jwt.decode(token, jwt_secret(), algorithms=[jwt_algorithm()],
                      options={"require": ["sub", "exp", "iat"]})
