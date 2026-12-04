"""POST /ai/ingest: document-service -> extract -> token chunks -> embed -> Qdrant (04 section 2.1)."""
from __future__ import annotations

import hashlib
import io
import re
import time
from typing import Any

import tiktoken

from app import clients, llm, vectors
from app.config import settings
from app.core import ApiError, log_info, now_iso

PAGE_RE = re.compile(r"^<<PAGE (\d+)>>\s*$")
EMBED_BATCH = 16


class IngestFailure(Exception):
    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message, self.code = message, code   # code set only when a dependency is down


# ----------------------------------------------------------------------------- extraction
def extract(name: str, data: bytes) -> list[tuple[int, str]]:
    """[(page, text)] for .txt/.md (<<PAGE n>> markers), .pdf (pypdf pages), .docx (page 1)."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    pages: list[tuple[int, str]] = []
    if ext in ("txt", "md"):
        page, buf = 1, []
        for line in data.decode("utf-8", errors="replace").splitlines():
            m = PAGE_RE.match(line)
            if m:
                pages.append((page, "\n".join(buf)))
                page, buf = int(m.group(1)), []
            else:
                buf.append(line)
        pages.append((page, "\n".join(buf)))
    elif ext == "pdf":
        from pypdf import PdfReader
        for i, p in enumerate(PdfReader(io.BytesIO(data)).pages, start=1):
            pages.append((i, p.extract_text() or ""))
    elif ext == "docx":
        import docx
        d = docx.Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs]
        parts += [c.text for t in d.tables for r in t.rows for c in r.cells]
        pages.append((1, "\n".join(parts)))
    else:
        raise IngestFailure("unsupported file type")
    return [(p, t) for p, t in pages if t.strip()]


# ----------------------------------------------------------------------------- chunking
def chunk(pages: list[tuple[int, str]], size: int, overlap: int, encoding: str) -> list[tuple[int, str]]:
    """Token windows over the whole document; page = page of the chunk's first token."""
    enc = tiktoken.get_encoding(encoding)
    tokens: list[int] = []
    starts: list[tuple[int, int]] = []          # (token offset, page)
    for page, text in pages:
        starts.append((len(tokens), page))
        tokens.extend(enc.encode(text, disallowed_special=()))
    total, stride, out, start = len(tokens), size - overlap, [], 0
    while total:
        end = min(start + size, total)
        page = [p for off, p in starts if off <= start][-1]
        text = enc.decode(tokens[start:end]).strip()
        if text:
            out.append((page, text))
        if end == total:
            break
        start += stride
    return out


# ----------------------------------------------------------------------------- one document
def _embed_all(texts: list[str]) -> tuple[list[list[float]], int]:
    vecs, tokens = [], 0
    for i in range(0, len(texts), EMBED_BATCH):
        batch_vecs, t = llm.get_llm().embed(texts[i:i + EMBED_BATCH])
        vecs.extend(batch_vecs)
        tokens += t
    for v in vecs:
        if len(v) != settings.embedding_dimensions:
            raise IngestFailure(f"embedding dimension {len(v)} != {settings.embedding_dimensions}")
    return vecs, tokens


def _ingest_one(item: dict, force: bool, identity: dict[str, str],
                store: vectors.VectorStore) -> tuple[dict[str, Any], int, int, int]:
    """-> (report entry, chunks_upserted, chunks_deleted, embedding_tokens)."""
    name = item["name"]
    data = clients.get_document(name, identity)
    content_hash = hashlib.sha256(data).hexdigest()
    try:
        existing = store.existing_hash(name)
    except Exception as exc:  # noqa: BLE001
        raise IngestFailure("vector database unavailable", "VECTOR_DB_UNAVAILABLE") from exc
    entry = {"document_name": name, "status": "UNCHANGED", "chunks": 0, "content_hash": content_hash, "error": None}
    if existing == content_hash and not force:
        try:
            entry["chunks"] = len(store.chunk_ids(name))
        except Exception as exc:  # noqa: BLE001
            raise IngestFailure("vector database unavailable", "VECTOR_DB_UNAVAILABLE") from exc
        return entry, 0, 0, 0
    try:
        pages = extract(name, data)
    except IngestFailure:
        raise
    except Exception as exc:  # noqa: BLE001  (malformed pdf/docx)
        raise IngestFailure("could not parse document") from exc
    chunks = chunk(pages, settings.chunk_size, settings.chunk_overlap, settings.tokenizer_encoding)
    if not chunks:
        raise IngestFailure("no extractable text")
    payloads = []
    for idx, (page, text) in enumerate(chunks):
        payloads.append({"document_name": name, "blob_path": item.get("blob_path") or f"bank-policies/{name}",
                         "page": page, "chunk_id": f"{name}#p{page}-c{idx}", "content_hash": content_hash,
                         "upload_date": item.get("last_modified"), "text": text})
    vecs, tokens = _embed_all([p["text"] for p in payloads])
    try:
        store.upsert(list(zip(vecs, payloads)))                       # new chunks first ...
        stale = store.chunk_ids(name) - {p["chunk_id"] for p in payloads}
        store.delete_chunks(stale)                                   # ... then prune stale ones
    except Exception as exc:  # noqa: BLE001
        raise IngestFailure("vector database unavailable", "VECTOR_DB_UNAVAILABLE") from exc
    entry["status"] = "INGESTED" if existing is None else "UPDATED"
    entry["chunks"] = len(payloads)
    return entry, len(payloads), len(stale), tokens


# ----------------------------------------------------------------------------- run
def run(row: dict[str, Any], document_name: str | None, force: bool, identity: dict[str, str]) -> dict[str, Any]:
    started, t0 = now_iso(), time.perf_counter()
    row["model_deployment"] = row["embedding_deployment"] = settings.embedding_deployment
    store = vectors.get_store()
    try:
        store.ensure_collection()
        existing_docs = store.chunks_per_document()
    except vectors.CollectionMismatch:
        raise
    except Exception as exc:  # noqa: BLE001
        raise vectors.unavailable() from exc
    listing = clients.list_documents(identity)
    by_name = {i["name"]: i for i in listing}
    if document_name is not None:
        if document_name not in by_name:
            raise ApiError(404, "DOCUMENT_NOT_FOUND", f"Document not found: {document_name}")
        selected = [by_name[document_name]]
    else:
        selected = listing

    docs: list[dict[str, Any]] = []
    upserted = deleted = tokens = 0
    dep_codes: list[str | None] = []
    for item in selected:
        d0 = time.perf_counter()
        try:
            entry, up, de, tok = _ingest_one(item, force, identity, store)
            dep_codes.append(None)
        except (IngestFailure, ApiError) as exc:
            code = exc.code if isinstance(exc, IngestFailure) else (exc.code if exc.status == 502 else None)
            entry, up, de, tok = ({"document_name": item["name"], "status": "FAILED", "chunks": 0,
                                   "content_hash": None, "error": exc.message}, 0, 0, 0)
            dep_codes.append(code or "")
        except llm.ContentFiltered:
            entry, up, de, tok = ({"document_name": item["name"], "status": "FAILED", "chunks": 0,
                                   "content_hash": None, "error": "content filtered"}, 0, 0, 0)
            dep_codes.append("")
        docs.append(entry)
        upserted, deleted, tokens = upserted + up, deleted + de, tokens + tok
        log_info("ingest document", document_name=entry["document_name"], status=entry["status"],
                 chunks=entry["chunks"], embedding_tokens=tok, duration_ms=round((time.perf_counter() - d0) * 1000))

    if document_name is None:
        for name in sorted(set(existing_docs) - set(by_name)):
            try:
                store.delete_document(name)
            except Exception as exc:  # noqa: BLE001
                raise vectors.unavailable() from exc
            docs.append({"document_name": name, "status": "REMOVED", "chunks": existing_docs[name],
                         "content_hash": None, "error": None})
            deleted += existing_docs[name]
            log_info("ingest document", document_name=name, status="REMOVED", chunks=existing_docs[name])

    row["embedding_tokens"] = tokens
    if dep_codes and all(dep_codes):     # every attempted document failed because a dependency is down
        raise ApiError(502, dep_codes[0], "A dependency failed for every document")
    try:
        points = store.points_count()
    except Exception as exc:  # noqa: BLE001
        raise vectors.unavailable() from exc
    return {
        "started_at": started, "finished_at": now_iso(), "duration_ms": round((time.perf_counter() - t0) * 1000),
        "documents": docs,
        "totals": {"documents": len(docs), "chunks_upserted": upserted, "chunks_deleted": deleted,
                   "embedding_tokens": tokens},
        "collection": {"name": store.collection, "points_count": points},
    }
