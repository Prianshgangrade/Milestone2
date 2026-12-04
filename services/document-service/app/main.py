"""document-service: ADMIN-only policy document store on Azure Blob (context/02 section 9)."""
from __future__ import annotations

import os
import re
import threading
from contextlib import asynccontextmanager
from datetime import timezone

from fastapi import Depends, FastAPI, File, UploadFile
from fastapi.responses import JSONResponse, Response

from . import blob_store
from .core import ApiError, add_health, install, log_info, require_admin

NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
CONTENT_TYPES = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _allowed_extensions() -> set[str]:
    raw = os.getenv("DOCUMENT_ALLOWED_EXTENSIONS", ".pdf,.docx,.txt,.md")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def _max_bytes() -> int:
    return int(float(os.getenv("DOCUMENT_MAX_UPLOAD_MB", "10")) * 1024 * 1024)


def _ext(name: str) -> str:
    return os.path.splitext(name)[1].lower()


def _iso(dt) -> str | None:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def _item(p: dict) -> dict:
    name = p["name"]
    return {"name": name, "blob_path": f"{blob_store.container_name()}/{name}",
            "size_bytes": p["size_bytes"],
            "content_type": p.get("content_type") or CONTENT_TYPES.get(_ext(name), "application/octet-stream"),
            "last_modified": _iso(p.get("last_modified")), "etag": p.get("etag")}


@asynccontextmanager
async def lifespan(_: FastAPI):
    threading.Thread(target=blob_store.warm_up, daemon=True).start()
    yield


app = FastAPI(title="document-service", lifespan=lifespan)
install(app)
add_health(app, {"blob_storage_config": blob_store.config_ok})


@app.post("/documents")
def upload_document(file: UploadFile | None = File(None), _=Depends(require_admin)):
    if file is None or not file.filename:
        raise ApiError(422, "VALIDATION_ERROR", "file: a non-empty file is required")
    name = re.split(r"[\\/]", file.filename)[-1]
    if not NAME_RE.match(name):
        raise ApiError(422, "VALIDATION_ERROR", "file: name must match ^[A-Za-z0-9._-]{1,128}$")
    ext = _ext(name)
    if ext not in _allowed_extensions() or ext not in CONTENT_TYPES:
        raise ApiError(422, "UNSUPPORTED_FILE_TYPE", f"Unsupported file type '{ext}'")
    limit = _max_bytes()
    data = file.file.read(limit + 1)
    if not data:
        raise ApiError(422, "VALIDATION_ERROR", "file: a non-empty file is required")
    if len(data) > limit:
        raise ApiError(422, "FILE_TOO_LARGE", f"File exceeds {os.getenv('DOCUMENT_MAX_UPLOAD_MB', '10')} MB")
    props, replaced = blob_store.get_store().put(name, data, CONTENT_TYPES[ext])
    log_info("document uploaded", document=name, size_bytes=len(data), replaced=replaced)
    return JSONResponse(status_code=200 if replaced else 201, content={**_item(props), "replaced": replaced})


@app.get("/documents")
def list_documents(_=Depends(require_admin)):
    items = sorted((_item(p) for p in blob_store.get_store().list()), key=lambda i: i["name"])
    return {"items": items, "total": len(items)}


@app.get("/documents/{name}")
def get_document(name: str, _=Depends(require_admin)):
    if not NAME_RE.match(name):
        raise blob_store.not_found()
    data, props = blob_store.get_store().get(name)
    item = _item(props)
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    if item["etag"]:
        headers["ETag"] = item["etag"]
    return Response(content=data, media_type=item["content_type"], headers=headers)


@app.delete("/documents/{name}")
def delete_document(name: str, _=Depends(require_admin)):
    if not NAME_RE.match(name):
        raise blob_store.not_found()
    blob_store.get_store().delete(name)
    log_info("document deleted", document=name)
    return {"name": name, "deleted": True}
