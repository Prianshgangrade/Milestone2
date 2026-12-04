import uuid
from datetime import date, timedelta

USER = str(uuid.uuid4())
HDRS = {"X-User-Id": USER, "X-User-Role": "CUSTOMER"}
BODY = {"full_name": "Asha Rao", "date_of_birth": "1994-05-17",
        "phone": "+91 98765 43210", "address": "12 MG Road, Pune 411001"}


def test_create_uses_header_user_id_and_ignores_body(client):
    r = client.post("/customers", json={**BODY, "user_id": str(uuid.uuid4()), "kyc_status": "REJECTED"},
                    headers=HDRS)
    assert r.status_code == 201
    data = r.json()
    assert data["user_id"] == USER
    assert data["kyc_status"] == "VERIFIED"
    assert data["date_of_birth"] == "1994-05-17"
    assert data["created_at"].endswith("Z")
    assert set(data) == {"customer_id", "user_id", "full_name", "date_of_birth", "phone",
                         "address", "kyc_status", "created_at"}


def test_duplicate_profile_409(client):
    assert client.post("/customers", json=BODY, headers=HDRS).status_code == 201
    r = client.post("/customers", json=BODY, headers=HDRS)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "PROFILE_ALREADY_EXISTS"


def test_future_dob_422(client):
    future = (date.today() + timedelta(days=2)).isoformat()
    r = client.post("/customers", json={**BODY, "date_of_birth": future}, headers=HDRS)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert err["message"].startswith("date_of_birth:")


def test_missing_identity_headers_401(client):
    r = client.post("/customers", json=BODY)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"
    assert client.get("/customers/me").status_code == 401


def test_me_200_and_404(client):
    r = client.get("/customers/me", headers=HDRS)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "CUSTOMER_NOT_FOUND"
    created = client.post("/customers", json=BODY, headers=HDRS).json()
    r = client.get("/customers/me", headers=HDRS)
    assert r.status_code == 200
    assert r.json() == created


def test_internal_lookup(client):
    created = client.post("/customers", json=BODY, headers=HDRS).json()
    r = client.get(f"/internal/customers/by-user/{USER}")
    assert r.status_code == 200
    assert r.json() == {"customer_id": created["customer_id"], "user_id": USER,
                        "full_name": "Asha Rao", "kyc_status": "VERIFIED"}
    r = client.get(f"/internal/customers/by-user/{uuid.uuid4()}")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "CUSTOMER_NOT_FOUND"
    assert client.get("/internal/customers/by-user/not-a-uuid").status_code == 422


def test_health(client, monkeypatch):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["service"] == "customer-service"
    monkeypatch.setenv("CUSTOMER_DB_URL", "postgresql://postgres@127.0.0.1:1/none")
    r = client.get("/health")
    assert r.status_code == 503
    assert r.json()["checks"] == {"database": "down"}
