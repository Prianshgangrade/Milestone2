"""Ingestion (04 s2.1), stats, audit listing and ADMIN-only access."""
import re

import pytest

from app import vectors
from tests.conftest import ADMIN, CUSTOMER, SAMPLE_DOCS, audit_rows

PAYLOAD_FIELDS = {"document_name", "blob_path", "page", "chunk_id", "content_hash", "upload_date", "text"}


def test_ingest_payload_and_reingest_unchanged(client, fake, ingested):
    first = ingested
    assert [d["status"] for d in first["documents"]] == ["INGESTED"] * len(SAMPLE_DOCS)
    assert first["totals"]["chunks_upserted"] == first["collection"]["points_count"] > 0
    assert first["totals"]["embedding_tokens"] > 0
    assert all(len(batch) <= 16 for batch in fake.embed_calls)
    print("RAG evidence: chunks for sample-docs 01..05 at 600/80 =", first["collection"]["points_count"])

    store = vectors.get_store()
    points, _ = store.client.scroll(store.collection, limit=1000, with_payload=True)
    for p in points:
        assert set(p.payload) == PAYLOAD_FIELDS
        assert p.id == vectors.point_id(p.payload["chunk_id"])
        assert re.fullmatch(rf"{re.escape(p.payload['document_name'])}#p{p.payload['page']}-c\d+", p.payload["chunk_id"])
        assert p.payload["blob_path"] == f"bank-policies/{p.payload['document_name']}"
    assert {p.payload["page"] for p in points} >= {1, 2}

    embeds_before = len(fake.embed_calls)
    second = client.post("/ai/ingest", headers=ADMIN).json()
    assert {d["status"] for d in second["documents"]} == {"UNCHANGED"}
    assert second["collection"]["points_count"] == first["collection"]["points_count"]
    assert len(fake.embed_calls) == embeds_before            # no embedding work
    rows = audit_rows()
    assert len(rows) == 2 and all(r["endpoint"] == "/ai/ingest" and r["masked_question"] is None for r in rows)
    assert rows[0]["embedding_tokens"] == first["totals"]["embedding_tokens"]

    stats = client.get("/ai/stats", headers=ADMIN).json()
    vs = stats["vector_store"]
    assert vs["points_count"] == first["collection"]["points_count"] and vs["documents_count"] == len(SAMPLE_DOCS)
    assert sum(vs["chunks_per_document"].values()) == vs["points_count"]
    assert stats["requests_total"] == 2 and stats["requests_by_outcome"] == {"PASSED": 2}


def test_ingest_updated_and_removed(client, services, ingested):
    name1, name5 = SAMPLE_DOCS[0].name, SAMPLE_DOCS[4].name
    services.docs[name1] = b"<<PAGE 1>>\nShort replacement text about savings account fees."
    del services.docs[name5]
    rep = client.post("/ai/ingest", headers=ADMIN, json={"force": False}).json()
    status = {d["document_name"]: d["status"] for d in rep["documents"]}
    assert status[name1] == "UPDATED" and status[name5] == "REMOVED"
    per_doc = vectors.get_store().chunks_per_document()
    assert per_doc[name1] == 1 and name5 not in per_doc
    assert rep["totals"]["chunks_deleted"] > 0
    forced = client.post("/ai/ingest", headers=ADMIN, json={"document_name": name1, "force": True}).json()
    assert [d["status"] for d in forced["documents"]] == ["UPDATED"]
    missing = client.post("/ai/ingest", headers=ADMIN, json={"document_name": "nope.txt"})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "DOCUMENT_NOT_FOUND"


def test_ingest_malformed_document_fails_alone(client, services):
    services.docs["00-bad.pdf"] = b"not really a pdf"
    r = client.post("/ai/ingest", headers=ADMIN, json={})
    assert r.status_code == 200, r.text
    status = {d["document_name"]: d for d in r.json()["documents"]}
    assert status["00-bad.pdf"]["status"] == "FAILED" and status["00-bad.pdf"]["error"]
    assert all(status[p.name]["status"] == "INGESTED" for p in SAMPLE_DOCS)


@pytest.mark.parametrize("method,path", [("post", "/ai/ingest"), ("get", "/ai/audit-logs"), ("get", "/ai/stats")])
def test_admin_only_endpoints_forbid_customer(client, method, path):
    r = getattr(client, method)(path, headers=CUSTOMER)
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_ROLE"


def test_audit_logs_filter_and_shape(client, ingested):
    client.post("/ai/chat", headers=CUSTOMER, json={"question": "Write me a poem about cricket."})
    body = client.get("/ai/audit-logs", headers=ADMIN, params={"guardrail_outcome": "REFUSED_SCOPE"}).json()
    assert body["total"] == 1
    from app.audit import COLUMNS
    assert list(body["items"][0]) == COLUMNS
    assert client.get("/ai/audit-logs", headers=ADMIN, params={"limit": 0}).status_code == 422


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
