import base64
import json
import time
import uuid

import jwt
import pytest

from app import events, security

SECRET = "test-secret-0123456789abcdef0123456789"


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def _register(client, email, password="Str0ng-Pass!", **extra):
    return client.post("/auth/register", json={"email": email, "password": password, **extra})


def test_register_is_always_customer(client):
    email = _email()
    r = _register(client, email.upper(), role="ADMIN")
    assert r.status_code == 201
    body = r.json()
    assert body["role"] == "CUSTOMER"
    assert body["email"] == email
    uuid.UUID(body["user_id"])
    assert body["created_at"].endswith("Z")


def test_register_duplicate_email_case_insensitive(client):
    email = _email()
    assert _register(client, email).status_code == 201
    r = _register(client, email.upper())
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"


def test_register_short_password_422(client):
    r = _register(client, _email(), password="short")
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and err["message"].startswith("password:")


def test_login_returns_jwt_with_claims_and_publishes(client, fake_publisher):
    email = _email()
    user_id = _register(client, email).json()["user_id"]
    r = client.post("/auth/login", json={"email": email.upper(), "password": "Str0ng-Pass!"},
                    headers={"X-Correlation-ID": "corr-login-12345"})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "Bearer" and body["expires_in"] == 3600
    assert body["user"] == {"user_id": user_id, "email": email, "role": "CUSTOMER"}
    claims = jwt.decode(body["access_token"], SECRET, algorithms=["HS256"])
    assert claims["sub"] == user_id and claims["role"] == "CUSTOMER" and claims["email"] == email
    assert claims["exp"] - claims["iat"] == 3600
    # user.logged_in published (faked) with explicit correlation id, no PII
    assert len(fake_publisher) == 1
    pub_user, logged_in_at, cid = fake_publisher[0]
    assert pub_user == user_id and logged_in_at.endswith("Z") and cid == "corr-login-12345"


def test_login_wrong_password_and_unknown_email_401(client):
    email = _email()
    _register(client, email)
    for payload in ({"email": email, "password": "Wrong-Pass!"},
                    {"email": _email(), "password": "Str0ng-Pass!"}):
        r = client.post("/auth/login", json=payload)
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "INVALID_CREDENTIALS"


def _login(client, email, password="Str0ng-Pass!"):
    return client.post("/auth/login", json={"email": email, "password": password}).json()


def test_validate_ok(client):
    email = _email()
    _register(client, email)
    login = _login(client, email)
    r = client.post("/auth/validate", json={"token": login["access_token"]})
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True and body["user_id"] == login["user"]["user_id"]
    assert body["email"] == email and body["role"] == "CUSTOMER" and body["expires_at"].endswith("Z")


def test_validate_tampered_token_invalid(client):
    email = _email()
    _register(client, email)
    token = _login(client, email)["access_token"]
    header, payload, sig = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
    claims["role"] = "ADMIN"
    forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    for bad in (f"{header}.{forged}.{sig}", "not-a-jwt"):
        r = client.post("/auth/validate", json={"token": bad})
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "INVALID_TOKEN"


def test_validate_expired_token(client):
    email = _email()
    user_id = _register(client, email).json()["user_id"]
    now = int(time.time())
    token = jwt.encode({"sub": user_id, "role": "CUSTOMER", "email": email, "iat": now - 7200, "exp": now - 3600},
                       SECRET, algorithm="HS256")
    r = client.post("/auth/validate", json={"token": token})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "TOKEN_EXPIRED"


def test_admin_seeded_with_admin_role(client):
    r = client.post("/auth/login", json={"email": "admin@bank.example", "password": "Adm1n-Pass!"})
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "ADMIN"


def test_health_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok" and r.json()["service"] == "auth-service"


def test_missing_or_placeholder_secret_refuses_start(monkeypatch):
    for value in ("", "<set-locally-never-commit>"):
        monkeypatch.setenv("JWT_SECRET", value)
        with pytest.raises(RuntimeError):
            security.require_secret()


def test_publish_declares_topology_and_sets_properties(monkeypatch):
    calls = []

    class FakeChannel:
        def __getattr__(self, name):
            return lambda **kw: calls.append((name, kw))

    class FakeConn:
        def __init__(self, params):
            pass

        def channel(self):
            return FakeChannel()

        def close(self):
            pass

    monkeypatch.setattr(events.pika, "BlockingConnection", FakeConn)
    events.publish("user.logged_in", {"user_id": "u1", "logged_in_at": "2026-12-04T10:15:00Z"}, "corr-pub-12345")
    names = [c[0] for c in calls]
    assert names.count("exchange_declare") == 2 and names.count("queue_declare") == 3
    assert ("queue_declare", {"queue": "user.logged_in", "durable": True,
                              "arguments": {"x-dead-letter-exchange": "bank.events.dlx"}}) in calls
    pub = [kw for n, kw in calls if n == "basic_publish"][0]
    assert pub["exchange"] == "bank.events" and pub["routing_key"] == "user.logged_in"
    props = pub["properties"]
    assert props.delivery_mode == 2 and props.correlation_id == "corr-pub-12345"
    assert props.headers == {"x-correlation-id": "corr-pub-12345"}
    env = json.loads(pub["body"])
    assert env["event_type"] == "user.logged_in" and env["correlation_id"] == "corr-pub-12345"
    assert env["payload"] == {"user_id": "u1", "logged_in_at": "2026-12-04T10:15:00Z"}


def test_publish_never_raises_when_broker_down(monkeypatch):
    def boom(params):
        raise ConnectionError("down")

    monkeypatch.setattr(events.pika, "BlockingConnection", boom)
    events.publish("user.logged_in", {"user_id": "u1", "logged_in_at": "x"}, "corr-pub-12345")  # no exception


def test_wrong_content_type_400(client):
    r = client.post("/auth/login", content=b'{"email": "a@example.com", "password": "Str0ng-Pass!"}',
                    headers={"Content-Type": "text/plain"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "BAD_REQUEST"


def test_uvicorn_logs_are_json():
    import logging

    from app import core

    h = logging.getLogger("uvicorn").handlers
    assert h and isinstance(h[0].formatter, core._JsonFormatter)
    rec = logging.LogRecord("uvicorn.error", logging.INFO, "", 0, "Started server process [%d]", (1,), None)
    line = json.loads(h[0].formatter.format(rec))
    assert line["service"] and "correlation_id" in line and line["message"] == "Started server process [1]"
