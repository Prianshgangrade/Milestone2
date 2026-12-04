import uuid
from datetime import date, timedelta

USER = str(uuid.uuid4())
HDRS = {"X-User-Id": USER, "X-User-Role": "CUSTOMER"}
ADMIN_HDRS = {"X-User-Id": str(uuid.uuid4()), "X-User-Role": "ADMIN"}
BODY = {"full_name": "Asha Rao", "date_of_birth": "1994-05-17",
        "phone": "+91 98765 43210", "address": "12 MG Road, Pune 411001"}


def test_create_uses_header_user_id_and_starts_pending(client):
    r = client.post("/customers", json={**BODY, "user_id": str(uuid.uuid4()), "kyc_status": "VERIFIED"},
                    headers=HDRS)
    assert r.status_code == 201
    data = r.json()
    assert data["user_id"] == USER
    assert data["kyc_status"] == "PENDING"
    assert data["date_of_birth"] == "1994-05-17"
    assert data["created_at"].endswith("Z")
    assert set(data) == {"customer_id", "user_id", "full_name", "date_of_birth", "phone",
                         "address", "kyc_status", "created_at"}


def test_duplicate_profile_409(client):
    assert client.post("/customers", json=BODY, headers=HDRS).status_code == 201
    r = client.post("/customers", json=BODY, headers=HDRS)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "PROFILE_ALREADY_EXISTS"


def test_admin_kyc_queue_verify_reject_and_resubmit(client):
    created = client.post("/customers", json=BODY, headers=HDRS).json()
    cid = created["customer_id"]

    # Customer cannot list or decide KYC
    assert client.get("/customers", headers=HDRS).status_code == 403
    assert client.post(f"/customers/{cid}/kyc", json={"status": "VERIFIED"}, headers=HDRS).status_code == 403

    # Admin lists pending
    pending = client.get("/customers?status=PENDING", headers=ADMIN_HDRS)
    assert pending.status_code == 200 and pending.json()["total"] == 1
    assert pending.json()["items"][0]["customer_id"] == cid

    # Admin rejects -> customer can resubmit -> resets to PENDING -> Admin verifies
    rej = client.post(f"/customers/{cid}/kyc", json={"status": "REJECTED"}, headers=ADMIN_HDRS)
    assert rej.status_code == 200 and rej.json()["kyc_status"] == "REJECTED"

    resub = client.post("/customers", json={**BODY, "full_name": "Asha Rao Corrected"}, headers=HDRS)
    assert resub.status_code == 201 and resub.json()["kyc_status"] == "PENDING"
    assert resub.json()["full_name"] == "Asha Rao Corrected"

    ver = client.post(f"/customers/{cid}/kyc", json={"status": "VERIFIED"}, headers=ADMIN_HDRS)
    assert ver.status_code == 200 and ver.json()["kyc_status"] == "VERIFIED"
    assert client.get(f"/customers/{uuid.uuid4()}/kyc", headers=ADMIN_HDRS).status_code == 404
    assert client.post(f"/customers/{uuid.uuid4()}/kyc", json={"status": "VERIFIED"}, headers=ADMIN_HDRS).status_code == 404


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
                        "full_name": "Asha Rao", "kyc_status": "PENDING"}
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
