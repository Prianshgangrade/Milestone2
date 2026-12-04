import hashlib
import json
import os
import pathlib
import re
from types import SimpleNamespace as NS

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

REPO = pathlib.Path(__file__).resolve().parents[3]
ADMIN_URL = os.getenv("TEST_PG_ADMIN_URL", "postgresql://postgres@127.0.0.1:55433/postgres")
DB_NAME = f"ai_assistant_service_test_{os.getpid()}"
DIM = 256
os.environ.update({
    "AUDIT_DB_URL": f"{ADMIN_URL.rsplit('/', 1)[0]}/{DB_NAME}",
    "SERVICE_NAME": "ai-assistant-service",
    "JWT_SECRET": "test-secret",
    "AZURE_OPENAI_ENDPOINT": "https://example.invalid/",
    "AZURE_OPENAI_API_KEY": "test-key",
    "AZURE_OPENAI_API_VERSION": "2024-10-21",
    "AZURE_OPENAI_CHAT_DEPLOYMENT": "chat-test",
    "AZURE_OPENAI_EMBEDDING_DEPLOYMENT": "embed-test",
    "AZURE_OPENAI_EMBEDDING_DIMENSIONS": str(DIM),
    "AZURE_OPENAI_MAX_RETRIES": "3",
    "AZURE_OPENAI_RETRY_BASE_SECONDS": "0",
    "SIMILARITY_THRESHOLD": "0.1",
    "PROMPTS_DIR": str(REPO / "prompts"),
    "QDRANT_COLLECTION": "test_chunks",
    "INTERNAL_HTTP_BACKOFF_SECONDS": "0",
    "ACCOUNT_SERVICE_URL": "http://account",
    "TRANSACTION_SERVICE_URL": "http://tx",
    "DOCUMENT_SERVICE_URL": "http://docs",
})

USER_A = "5e5e5e5e-0000-4000-8000-000000000001"
USER_B = "22222222-2222-4222-8222-222222222222"
ADMIN_ID = "33333333-3333-4333-8333-333333333333"
ACCT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ACCT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
CUSTOMER = {"X-User-Id": USER_A, "X-User-Role": "CUSTOMER"}
ADMIN = {"X-User-Id": ADMIN_ID, "X-User-Role": "ADMIN"}
EVAL = {c["id"]: c for c in json.loads((REPO / "eval" / "eval_set.json").read_text(encoding="utf-8"))["cases"]}
SAMPLE_DOCS = sorted(p for p in (REPO / "sample-docs").glob("0[1-5]-*.txt"))


# ----------------------------------------------------------------------------- fake Azure OpenAI
def fake_vector(text: str) -> list[float]:
    """Deterministic bag-of-words hashing embedding."""
    v = [0.0] * DIM
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
    if not any(v):
        v[0] = 1.0
    return v


def completion(content=None, *, tool_calls=None, finish_reason="stop", usage=(100, 20)):
    tcs = [NS(id=f"call_{i}", function=NS(name=n, arguments=a)) for i, (n, a) in enumerate(tool_calls or [])]
    return NS(choices=[NS(finish_reason=finish_reason, message=NS(content=content, tool_calls=tcs or None))],
              usage=NS(prompt_tokens=usage[0], completion_tokens=usage[1]))


def rag_json(answer="NOT_FOUND", found=False, ids=(), confidence=0.0):
    return completion(json.dumps({"answer": answer, "found": found, "source_chunk_ids": list(ids),
                                  "confidence": confidence}))


def cite_first(answer, confidence=0.9, extra_ids=()):
    """Scripted model that cites the first retrieved chunk (+ optional invented ids)."""
    def respond(kw):
        ids = re.findall(r"\[chunk_id: ([^ |]+) \|", kw["messages"][-1]["content"])
        return rag_json(answer, True, ids[:1] + list(extra_ids), confidence)
    return respond


def api_error(cls, status, body=None, headers=None):
    import httpx2
    req = httpx2.Request("POST", "https://example.invalid/openai")
    return cls("error", response=httpx2.Response(status, request=req, headers=headers or {}), body=body)


class FakeAzure:
    def __init__(self):
        self.chat_script, self.chat_calls, self.embed_calls = [], [], []
        self.chat = NS(completions=NS(create=self._chat))
        self.embeddings = NS(create=self._embed)

    def _chat(self, **kw):
        self.chat_calls.append(kw)
        item = self.chat_script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item(kw) if callable(item) else item

    def _embed(self, *, input, model, **kw):
        self.embed_calls.append(list(input))
        return NS(data=[NS(embedding=fake_vector(t)) for t in input],
                  usage=NS(prompt_tokens=sum(len(t.split()) for t in input)))


# ----------------------------------------------------------------------------- fake services
class FakeServices:
    def __init__(self):
        self.docs = {p.name: p.read_bytes() for p in SAMPLE_DOCS}
        self.accounts = {ACCT_A: USER_A, ACCT_B: USER_B}
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        if host == "docs":
            assert request.headers.get("x-user-role") == "ADMIN"
            if path == "/documents":
                items = [{"name": n, "blob_path": f"bank-policies/{n}", "size_bytes": len(b),
                          "content_type": "text/plain", "last_modified": "2026-12-04T09:30:00Z", "etag": '"0x1"'}
                         for n, b in sorted(self.docs.items())]
                return httpx.Response(200, json={"items": items, "total": len(items)})
            name = path.rsplit("/", 1)[-1]
            if name in self.docs:
                return httpx.Response(200, content=self.docs[name])
            return httpx.Response(404, json={"error": {"code": "DOCUMENT_NOT_FOUND", "message": "x", "correlation_id": "x"}})
        if host == "account":
            aid = path.rsplit("/", 1)[-1]
            if aid not in self.accounts:
                return httpx.Response(404, json={"error": {"code": "ACCOUNT_NOT_FOUND", "message": "x", "correlation_id": "x"}})
            return httpx.Response(200, json={"account_id": aid, "account_number": "BK0010000001",
                                             "owner_user_id": self.accounts[aid], "account_type": "SAVINGS",
                                             "balance": 1000.0, "currency": "INR", "status": "ACTIVE"})
        if host == "tx":
            return httpx.Response(200, json={
                "account_id": ACCT_A, "account_number": "BK0010000001", "currency": "INR", "from": None, "to": None,
                "count": 2, "items": [
                    {"transaction_id": "t1", "date": "2026-12-04T10:15:00Z", "type": "TRANSFER_OUT",
                     "direction": "DEBIT", "amount": 500.0, "running_balance": 1000.0,
                     "description": "rent paid by rahul.verma@example.com", "counterparty_account_number": "BK******0002"},
                    {"transaction_id": "t2", "date": "2026-12-04T09:30:00Z", "type": "DEPOSIT", "direction": "CREDIT",
                     "amount": 1500.0, "running_balance": 1500.0, "description": "salary",
                     "counterparty_account_number": None}]})
        return httpx.Response(404)


# ----------------------------------------------------------------------------- fixtures
def _admin(sql: str) -> None:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(sql)


@pytest.fixture(scope="session", autouse=True)
def database():
    _admin(f'DROP DATABASE IF EXISTS "{DB_NAME}"')
    _admin(f'CREATE DATABASE "{DB_NAME}"')
    with psycopg.connect(os.environ["AUDIT_DB_URL"], autocommit=True) as conn:
        conn.execute((REPO / "services" / "ai-assistant-service" / "db" / "init.sql").read_text())
    yield
    _admin(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')


@pytest.fixture()
def fake():
    from app import llm
    f = FakeAzure()
    llm.set_llm(llm.LLM(client=f))
    yield f
    llm.set_llm(None)


@pytest.fixture()
def services():
    from app import clients
    s = FakeServices()
    clients.TRANSPORT = httpx.MockTransport(s.handler)
    yield s
    clients.TRANSPORT = None


@pytest.fixture()
def client(fake, services):
    from fastapi.testclient import TestClient
    from qdrant_client import QdrantClient

    from app import vectors
    from app.main import app

    vectors.set_store(vectors.VectorStore(QdrantClient(":memory:"), "test_chunks", DIM))
    with psycopg.connect(os.environ["AUDIT_DB_URL"], autocommit=True) as conn:
        conn.execute("TRUNCATE ai_audit_log")
    with TestClient(app) as c:
        yield c
    vectors.set_store(None)


@pytest.fixture()
def ingested(client):
    r = client.post("/ai/ingest", headers=ADMIN, json={})
    assert r.status_code == 200, r.text
    return r.json()


def audit_rows() -> list[dict]:
    with psycopg.connect(os.environ["AUDIT_DB_URL"], row_factory=dict_row) as conn:
        return conn.execute("SELECT * FROM ai_audit_log ORDER BY audit_id").fetchall()
