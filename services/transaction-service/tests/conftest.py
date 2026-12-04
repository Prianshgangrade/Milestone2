"""Fresh throwaway Postgres DB + fake account-service (httpx.MockTransport) + fake publisher."""
import json
import os
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import psycopg
import pytest

ADMIN_URL = os.environ.get("TEST_PG_ADMIN_URL", "postgresql://postgres@127.0.0.1:55433/postgres")
DB_NAME = f"transaction_service_test_{os.getpid()}"

with psycopg.connect(ADMIN_URL, autocommit=True) as _c:
    _c.execute(f'DROP DATABASE IF EXISTS "{DB_NAME}"')
    _c.execute(f'CREATE DATABASE "{DB_NAME}"')
_TEST_URL = ADMIN_URL.rsplit("/", 1)[0] + "/" + DB_NAME
with psycopg.connect(_TEST_URL, autocommit=True) as _c:
    _c.execute((Path(__file__).parent.parent / "db" / "init.sql").read_text())

os.environ["TRANSACTION_DB_URL"] = _TEST_URL
os.environ["ACCOUNT_SERVICE_URL"] = "http://account-service:8003"
os.environ["INTERNAL_HTTP_BACKOFF_SECONDS"] = "0"
os.environ.pop("RABBITMQ_URL", None)

from fastapi.testclient import TestClient  # noqa: E402

from app import clients, events  # noqa: E402
from app.main import app  # noqa: E402

U1, U2 = str(uuid.uuid4()), str(uuid.uuid4())
A1, A2 = str(uuid.uuid4()), str(uuid.uuid4())


class FakeAccounts:
    """In-memory account-service internal API with reference_id replay semantics."""

    def __init__(self):
        self.accounts = {
            A1: {"account_id": A1, "account_number": "BK0010000001", "owner_user_id": U1, "balance": Decimal("0")},
            A2: {"account_id": A2, "account_number": "BK0010000002", "owner_user_id": U2, "balance": Decimal("0")},
        }
        self.movements: dict = {}
        self.seq = 0
        self.transfer_calls = 0

    def _view(self, a):
        return {**a, "balance": float(a["balance"]), "account_type": "SAVINGS", "currency": "INR", "status": "ACTIVE"}

    @staticmethod
    def _err(status, code, message):
        return httpx.Response(status, json={"error": {"code": code, "message": message, "correlation_id": "x"}})

    def _apply(self, acct_id, direction, amount, ref):
        key = (ref, acct_id, direction)
        if key in self.movements:
            return {**self.movements[key], "replayed": True}
        a = self.accounts[acct_id]
        a["balance"] += amount if direction == "CREDIT" else -amount
        self.seq += 1
        self.movements[key] = {"account_id": acct_id, "balance_after": float(a["balance"]), "ledger_seq": self.seq}
        return {**self.movements[key], "replayed": False}

    def handle(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")  # internal, accounts, ...
        body = json.loads(request.content) if request.content else {}
        if request.method == "GET" and parts[2] == "by-number":
            match = [a for a in self.accounts.values() if a["account_number"] == parts[3]]
            return httpx.Response(200, json=self._view(match[0])) if match else \
                self._err(404, "ACCOUNT_NOT_FOUND", "Account not found")
        if request.method == "GET":
            a = self.accounts.get(parts[2])
            return httpx.Response(200, json=self._view(a)) if a else self._err(404, "ACCOUNT_NOT_FOUND", "Account not found")
        amount = Decimal(str(body["amount"]))
        ref = body["reference_id"]
        if parts[2] == "transfer":
            self.transfer_calls += 1
            src, dst = body["from_account_id"], body["to_account_id"]
            replay = (ref, src, "DEBIT") in self.movements
            if not replay and self.accounts[src]["balance"] < amount:
                return self._err(409, "INSUFFICIENT_FUNDS", f"Insufficient funds: requested {amount:.2f}, "
                                 f"available {self.accounts[src]['balance']:.2f}")
            f, t = self._apply(src, "DEBIT", amount, ref), self._apply(dst, "CREDIT", amount, ref)
            return httpx.Response(200, json={"reference_id": ref, "from": f, "to": t, "replayed": f["replayed"]})
        acct_id, op = parts[2], parts[3]
        direction = "DEBIT" if op == "debit" else "CREDIT"
        if direction == "DEBIT" and (ref, acct_id, "DEBIT") not in self.movements \
                and self.accounts[acct_id]["balance"] < amount:
            return self._err(409, "INSUFFICIENT_FUNDS", f"Insufficient funds: requested {amount:.2f}, "
                             f"available {self.accounts[acct_id]['balance']:.2f}")
        res = self._apply(acct_id, direction, amount, ref)
        return httpx.Response(200, json={**res, "reference_id": ref, "direction": direction, "amount": float(amount)})


@pytest.fixture(scope="session", autouse=True)
def _drop_db():
    yield
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')


@pytest.fixture
def fake(monkeypatch):
    with psycopg.connect(_TEST_URL, autocommit=True) as c:
        c.execute("TRUNCATE transactions, idempotency_keys")
    f = FakeAccounts()
    f.published = []
    monkeypatch.setattr(clients, "TRANSPORT", httpx.MockTransport(f.handle))
    monkeypatch.setattr(events, "publish_event", lambda et, payload, cid: f.published.append((et, payload, cid)))
    return f


@pytest.fixture
def client(fake):
    return TestClient(app)


def hdr(user):
    return {"X-User-Id": user, "X-User-Role": "CUSTOMER", "X-Correlation-ID": "test-corr-0001"}
