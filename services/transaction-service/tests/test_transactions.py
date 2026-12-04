import threading
import time
from datetime import datetime, timedelta, timezone

import httpx
import psycopg

from app import clients, events
from conftest import A1, A2, U1, U2, _TEST_URL, hdr


def _deposit(client, amount=1500.00, desc="salary"):
    return client.post("/transactions/deposit", headers=hdr(U1),
                       json={"account_id": A1, "amount": amount, "description": desc})


def _transfer(client, rid="req-0000-0001", amount=500.00, user=U1, src=A1):
    return client.post("/transactions/transfer", headers=hdr(user),
                       json={"requestId": rid, "from_account_id": src, "to_account_number": "BK0010000002",
                             "amount": amount, "description": "rent"})


def test_deposit_returns_balance_after(client):
    r = _deposit(client)
    assert r.status_code == 201
    body = r.json()
    assert body["type"] == "DEPOSIT" and body["balance_after"] == 1500.0 and body["amount"] == 1500.0
    assert body["currency"] == "INR" and body["description"] == "salary"


def test_withdraw_above_balance_409_and_no_row_left(client):
    _deposit(client, 100.00)
    r = client.post("/transactions/withdraw", headers=hdr(U1), json={"account_id": A1, "amount": 250.00})
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "INSUFFICIENT_FUNDS"
    assert err["message"] == "Insufficient funds: requested 250.00, available 100.00"
    with psycopg.connect(_TEST_URL) as c:
        assert c.execute("SELECT count(*) FROM transactions WHERE type = 'WITHDRAWAL'").fetchone()[0] == 0


def test_transfer_then_replay_is_idempotent(client, fake):
    _deposit(client)
    first = _transfer(client)
    assert first.status_code == 201
    b1 = first.json()
    assert b1["from_balance_after"] == 1000.0 and b1["idempotent_replay"] is False
    assert b1["requestId"] == "req-0000-0001" and b1["to_account_id"] == A2 and b1["status"] == "COMPLETED"

    second = _transfer(client)
    assert second.status_code == 200
    b2 = second.json()
    assert b2["idempotent_replay"] is True and b2["transaction_id"] == b1["transaction_id"]
    assert fake.transfer_calls == 1
    assert len(fake.published) == 1
    event_type, payload, cid = fake.published[0]
    assert event_type == "transfer.completed" and cid == "test-corr-0001"
    assert payload["from_user_id"] == U1 and payload["to_user_id"] == U2
    assert payload["from_account_number"] == "BK0010000001" and payload["requestId"] == "req-0000-0001"
    assert payload["amount"] == 500.0


def test_concurrent_resume_waits_for_inflight_transfer(client, fake, monkeypatch):
    """A resume of a PENDING requestId waits on the key lock, then replays (never deletes/double-applies)."""
    _deposit(client)
    results = {}

    def slow_transfer(request):
        if request.url.path.endswith("/transfer") and "thread" not in results:
            results["thread"] = threading.Thread(target=lambda: results.__setitem__("second", _transfer(client)))
            results["thread"].start()
            time.sleep(0.5)  # the second request is now blocked on the idempotency key lock
        return fake.handle(request)

    monkeypatch.setattr(clients, "TRANSPORT", httpx.MockTransport(slow_transfer))
    first = _transfer(client)
    results["thread"].join(10)
    assert first.status_code == 201
    assert results["second"].status_code == 200 and results["second"].json()["idempotent_replay"] is True
    assert fake.transfer_calls == 1 and len(fake.published) == 1


def test_same_request_id_different_amount_409(client):
    _deposit(client)
    assert _transfer(client).status_code == 201
    r = _transfer(client, amount=600.00)
    assert r.status_code == 409 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_transfer_from_foreign_account_403(client, fake):
    r = _transfer(client, rid="req-0000-0002", user=U2, src=A1)
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_RESOURCE"
    assert fake.transfer_calls == 0


def test_statement_newest_first_and_filters(client):
    _deposit(client)
    _transfer(client)
    r = client.get(f"/accounts/{A1}/statement", headers=hdr(U1))
    assert r.status_code == 200
    s = r.json()
    assert s["account_number"] == "BK0010000001" and s["count"] == 2 and s["from"] is None
    out, dep = s["items"]
    assert out["type"] == "TRANSFER_OUT" and out["direction"] == "DEBIT" and out["running_balance"] == 1000.0
    assert out["counterparty_account_number"] == "BK******0002"
    assert dep["type"] == "DEPOSIT" and dep["direction"] == "CREDIT" and dep["running_balance"] == 1500.0
    assert dep["counterparty_account_number"] is None

    today = datetime.now(timezone.utc).date()
    tomorrow = (today + timedelta(days=1)).isoformat()
    assert client.get(f"/accounts/{A1}/statement?from={today}&to={today}", headers=hdr(U1)).json()["count"] == 2
    assert client.get(f"/accounts/{A1}/statement?from={tomorrow}", headers=hdr(U1)).json()["count"] == 0
    bad = client.get(f"/accounts/{A1}/statement?from={tomorrow}&to={today}", headers=hdr(U1))
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "INVALID_DATE_RANGE"
    assert client.get(f"/accounts/{A1}/statement?from=04-12-2026", headers=hdr(U1)).status_code == 422


def test_statement_of_other_users_account_403(client):
    r = client.get(f"/accounts/{A1}/statement", headers=hdr(U2))
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_RESOURCE"


def test_health(client, monkeypatch):
    monkeypatch.setattr(events, "ping", lambda: True)
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    monkeypatch.setattr(events, "ping", lambda: False)
    r = client.get("/health")
    assert r.status_code == 503 and r.json()["checks"] == {"database": "ok", "rabbitmq": "down"}
