import re
import uuid

ADMIN = {"X-User-Id": str(uuid.uuid4()), "X-User-Role": "ADMIN"}
CUSTOMER = {"X-User-Id": str(uuid.uuid4()), "X-User-Role": "CUSTOMER"}


def upload(client, name, data, headers=ADMIN):
    return client.post("/documents", files={"file": (name, data, "application/octet-stream")}, headers=headers)


def test_customer_forbidden_on_all_endpoints(client):
    responses = [
        upload(client, "a.txt", b"x", CUSTOMER),
        client.get("/documents", headers=CUSTOMER),
        client.get("/documents/a.txt", headers=CUSTOMER),
        client.delete("/documents/a.txt", headers=CUSTOMER),
    ]
    for r in responses:
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "FORBIDDEN_ROLE"
    assert client.get("/documents").status_code == 401


def test_upload_new_then_replace(client):
    r = upload(client, "01-savings-account-terms.txt", b"hello")
    assert r.status_code == 201
    body = r.json()
    assert set(body) == {"name", "blob_path", "size_bytes", "content_type", "last_modified", "etag", "replaced"}
    assert body["name"] == "01-savings-account-terms.txt"
    assert body["blob_path"] == "bank-policies/01-savings-account-terms.txt"
    assert body["size_bytes"] == 5
    assert body["content_type"] == "text/plain"
    assert re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$", body["last_modified"])
    assert body["replaced"] is False

    r2 = upload(client, "01-savings-account-terms.txt", b"hello again")
    assert r2.status_code == 200
    assert r2.json()["replaced"] is True and r2.json()["size_bytes"] == 11


def test_unsupported_type(client):
    r = upload(client, "malware.exe", b"MZ")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"


def test_file_too_large(client):
    r = upload(client, "big.txt", b"a" * (1024 * 1024 + 1))
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_empty_file_and_bad_name(client):
    assert upload(client, "empty.txt", b"").json()["error"]["code"] == "VALIDATION_ERROR"
    r = upload(client, "bad name!.txt", b"x")
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_list_sorted(client):
    upload(client, "b.md", b"bb")
    upload(client, "a.pdf", b"%PDF")
    r = client.get("/documents", headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    assert [i["name"] for i in body["items"]] == ["a.pdf", "b.md"]
    assert set(body["items"][0]) == {"name", "blob_path", "size_bytes", "content_type", "last_modified", "etag"}
    assert body["items"][1]["content_type"] == "text/markdown"


def test_get_returns_bytes_and_headers(client):
    etag = upload(client, "policy.txt", b"policy text").json()["etag"]
    r = client.get("/documents/policy.txt", headers=ADMIN)
    assert r.status_code == 200
    assert r.content == b"policy text"
    assert r.headers["content-type"].startswith("text/plain")
    assert r.headers["content-disposition"] == 'attachment; filename="policy.txt"'
    assert r.headers["etag"] == etag
    assert r.headers["x-correlation-id"]


def test_get_missing_404(client):
    r = client.get("/documents/nope.txt", headers=ADMIN)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "DOCUMENT_NOT_FOUND"


def test_delete_then_404(client):
    upload(client, "gone.txt", b"x")
    r = client.delete("/documents/gone.txt", headers=ADMIN)
    assert r.status_code == 200
    assert r.json() == {"name": "gone.txt", "deleted": True}
    assert client.get("/documents/gone.txt", headers=ADMIN).status_code == 404
    r2 = client.delete("/documents/gone.txt", headers=ADMIN)
    assert r2.status_code == 404 and r2.json()["error"]["code"] == "DOCUMENT_NOT_FOUND"


def test_health_ok_and_degraded(client, monkeypatch):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "<set-locally-never-commit>")
    r = client.get("/health")
    assert r.status_code == 503
    assert r.json()["status"] == "degraded"
