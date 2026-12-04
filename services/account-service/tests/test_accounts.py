import re
import uuid

import httpx

from app import clients
from conftest import user_headers


def open_account(client, uid, account_type="SAVINGS"):
    r = client.post("/accounts", json={"account_type": account_type}, headers=user_headers(uid))
    assert r.status_code == 201, r.text
    return r.json()


def credit(client, account_id, amount, ref=None):
    return client.post(f"/internal/accounts/{account_id}/credit",
                       json={"amount": amount, "reference_id": ref or str(uuid.uuid4())})


def debit(client, account_id, amount, ref=None):
    return client.post(f"/internal/accounts/{account_id}/debit",
                       json={"amount": amount, "reference_id": ref or str(uuid.uuid4())})


def balance(client, account_id):
    return client.get(f"/internal/accounts/{account_id}").json()["balance"]


# ----------------------------------------------------------------------------- open / read
def test_open_account_requires_customer_profile(client, customer_service):
    customer_service.status = 404
    uid = str(uuid.uuid4())
    r = client.post("/accounts", json={"account_type": "SAVINGS"}, headers=user_headers(uid))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CUSTOMER_PROFILE_REQUIRED"
    assert customer_service.paths == [f"/internal/customers/by-user/{uid}"]


def test_open_account_requires_verified_kyc(client, customer_service):
    customer_service.kyc_status = "PENDING"
    r = client.post("/accounts", json={"account_type": "SAVINGS"}, headers=user_headers())
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "KYC_NOT_VERIFIED"


def test_open_account_created_with_zero_balance(client, customer_service):
    r = client.post("/accounts", json={"account_type": "CURRENT"}, headers=user_headers())
    assert r.status_code == 201
    body = r.json()
    assert re.fullmatch(r"BK\d{10}", body["account_number"])
    assert body["account_type"] == "CURRENT" and body["currency"] == "INR" and body["status"] == "ACTIVE"
    assert body["balance"] == 0 and '"balance":0.00' in r.text
    assert body["created_at"].endswith("Z")


def test_open_account_upstream_down_502(client, monkeypatch):
    def boom(_req):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(clients, "TRANSPORT", httpx.MockTransport(boom))
    r = client.post("/accounts", json={"account_type": "SAVINGS"}, headers=user_headers())
    assert r.status_code == 502 and r.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"


def test_list_returns_own_accounts_only(client, customer_service):
    me, other = str(uuid.uuid4()), str(uuid.uuid4())
    first = open_account(client, me)
    second = open_account(client, me, "CURRENT")
    open_account(client, other)
    r = client.get("/accounts", headers=user_headers(me))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    assert [a["account_id"] for a in body["items"]] == [second["account_id"], first["account_id"]]
    assert client.get("/accounts").status_code == 401


def test_get_account_owner_rules(client, customer_service):
    owner = str(uuid.uuid4())
    acct = open_account(client, owner)
    assert client.get(f"/accounts/{acct['account_id']}", headers=user_headers(owner)).status_code == 200
    r = client.get(f"/accounts/{acct['account_id']}", headers=user_headers())
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_RESOURCE"
    r = client.get(f"/accounts/{uuid.uuid4()}", headers=user_headers(owner))
    assert r.status_code == 404 and r.json()["error"]["code"] == "ACCOUNT_NOT_FOUND"
    assert client.get("/accounts/not-a-uuid", headers=user_headers(owner)).status_code == 422


def test_internal_lookup_by_id_and_number(client, customer_service):
    owner = str(uuid.uuid4())
    acct = open_account(client, owner)
    by_id = client.get(f"/internal/accounts/{acct['account_id']}").json()
    by_num = client.get(f"/internal/accounts/by-number/{acct['account_number']}").json()
    assert by_id == by_num and by_id["owner_user_id"] == owner
    assert set(by_id) == {"account_id", "account_number", "owner_user_id", "account_type", "balance",
                          "currency", "status"}
    assert client.get("/internal/accounts/by-number/BK9999999999").status_code == 404


# ----------------------------------------------------------------------------- money movements
def test_debit_insufficient_funds(client, customer_service):
    acct = open_account(client, str(uuid.uuid4()))
    credit(client, acct["account_id"], 100)
    r = debit(client, acct["account_id"], 250)
    assert r.status_code == 409
    assert r.json()["error"] == {"code": "INSUFFICIENT_FUNDS",
                                 "message": "Insufficient funds: requested 250.00, available 100.00",
                                 "correlation_id": r.headers["X-Correlation-ID"]}
    assert debit(client, str(uuid.uuid4()), 1).status_code == 404


def test_credit_then_debit_updates_balance(client, customer_service):
    acct = open_account(client, str(uuid.uuid4()))
    c = credit(client, acct["account_id"], 500.5)
    assert c.status_code == 200
    assert c.json()["direction"] == "CREDIT" and c.json()["balance_after"] == 500.5 and c.json()["replayed"] is False
    d = debit(client, acct["account_id"], "120.25")
    assert d.status_code == 200
    body = d.json()
    assert body["direction"] == "DEBIT" and body["amount"] == 120.25 and '"balance_after":380.25' in d.text
    assert body["ledger_seq"] > c.json()["ledger_seq"]
    assert balance(client, acct["account_id"]) == 380.25
    assert debit(client, acct["account_id"], 0).status_code == 422
    assert debit(client, acct["account_id"], 1.234).status_code == 422
    assert credit(client, acct["account_id"], 10000000.01).status_code == 422


def test_replay_returns_stored_result(client, customer_service):
    acct = open_account(client, str(uuid.uuid4()))
    ref = str(uuid.uuid4())
    first = credit(client, acct["account_id"], 100, ref).json()
    again = credit(client, acct["account_id"], 100, ref).json()
    assert again["replayed"] is True
    assert {**again, "replayed": False} == first
    assert balance(client, acct["account_id"]) == 100


def test_transfer_moves_both_balances_and_replays(client, customer_service):
    a = open_account(client, str(uuid.uuid4()))
    b = open_account(client, str(uuid.uuid4()))
    credit(client, a["account_id"], 300)
    payload = {"from_account_id": a["account_id"], "to_account_id": b["account_id"],
               "amount": 120, "reference_id": str(uuid.uuid4())}
    r = client.post("/internal/accounts/transfer", json=payload)
    assert r.status_code == 200
    body = r.json()
    assert body["replayed"] is False and body["reference_id"] == payload["reference_id"]
    assert body["from"]["account_id"] == a["account_id"] and body["from"]["balance_after"] == 180
    assert body["to"]["account_id"] == b["account_id"] and body["to"]["balance_after"] == 120
    again = client.post("/internal/accounts/transfer", json=payload).json()
    assert again["replayed"] is True and again["from"] == body["from"] and again["to"] == body["to"]
    assert balance(client, a["account_id"]) == 180 and balance(client, b["account_id"]) == 120
    too_much = client.post("/internal/accounts/transfer", json={**payload, "amount": 1000,
                                                                "reference_id": str(uuid.uuid4())})
    assert too_much.status_code == 409 and too_much.json()["error"]["code"] == "INSUFFICIENT_FUNDS"


def test_concurrent_duplicate_transfer_is_replay(client, customer_service):
    """Two in-flight calls with one reference_id: the blocked one must replay, not 409."""
    import threading
    import time
    from decimal import Decimal

    import psycopg

    from app import ledger
    from conftest import TEST_URL

    a = open_account(client, str(uuid.uuid4()))
    b = open_account(client, str(uuid.uuid4()))
    credit(client, a["account_id"], 1000)
    ids = (uuid.UUID(a["account_id"]), uuid.UUID(b["account_id"]))
    ref, results = uuid.uuid4(), []
    with psycopg.connect(TEST_URL) as hold:  # hold the row locks so both calls pass the first replay check
        hold.execute("SELECT 1 FROM accounts WHERE account_id = ANY(%s) FOR UPDATE", (list(ids),))
        threads = [threading.Thread(target=lambda: results.append(ledger.transfer(*ids, Decimal("600"), ref)))
                   for _ in range(2)]
        for t in threads:
            t.start()
        time.sleep(0.5)
    for t in threads:
        t.join(10)
    assert sorted(r["replayed"] for r in results) == [False, True]
    assert balance(client, a["account_id"]) == 400


def test_transfer_same_account_400(client, customer_service):
    a = open_account(client, str(uuid.uuid4()))
    r = client.post("/internal/accounts/transfer", json={"from_account_id": a["account_id"],
                                                         "to_account_id": a["account_id"], "amount": 1,
                                                         "reference_id": str(uuid.uuid4())})
    assert r.status_code == 400 and r.json()["error"]["code"] == "SAME_ACCOUNT_TRANSFER"


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
