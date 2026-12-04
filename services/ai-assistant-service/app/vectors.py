"""Qdrant wrapper for collection `bank_policy_chunks` (03 section 7)."""
from __future__ import annotations

import time
import uuid
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from app.config import settings
from app.core import ApiError, log_info, log_warn

# Fixed namespace for deterministic point IDs (UUIDv5 of chunk_id). Never change it.
POINT_NAMESPACE = uuid.UUID("6f1c2b7e-3d4a-5e8f-9a0b-1c2d3e4f5a6b")


def point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(POINT_NAMESPACE, chunk_id))


class CollectionMismatch(RuntimeError):
    """Existing collection has a different vector size: fail startup, never recreate silently."""


def _doc_filter(document_name: str) -> qm.Filter:
    return qm.Filter(must=[qm.FieldCondition(key="document_name", match=qm.MatchValue(value=document_name))])


class VectorStore:
    def __init__(self, client: QdrantClient, collection: str, dim: int):
        self.client, self.collection, self.dim = client, collection, dim
        self._ready = False

    def ensure_collection(self) -> None:
        """Create if missing (cosine, dim, keyword indexes); different size -> CollectionMismatch (startup fails)."""
        if self._ready:
            return
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(self.collection, vectors_config=qm.VectorParams(
                size=self.dim, distance=qm.Distance.COSINE))
            for fld in ("document_name", "content_hash"):
                self.client.create_payload_index(self.collection, fld, qm.PayloadSchemaType.KEYWORD)
            log_info("qdrant collection created", collection=self.collection, size=self.dim)
        else:
            size = self.client.get_collection(self.collection).config.params.vectors.size
            if size != self.dim:
                raise CollectionMismatch(f"Qdrant collection {self.collection} has vector size {size}, "
                                   f"expected AZURE_OPENAI_EMBEDDING_DIMENSIONS={self.dim}")
        self._ready = True

    def ping(self) -> bool:
        self.client.get_collections()
        return True

    def _scroll(self, flt: qm.Filter | None, fields: list[str]) -> list[Any]:
        out, offset = [], None
        while True:
            points, offset = self.client.scroll(self.collection, scroll_filter=flt, limit=256, offset=offset,
                                                with_payload=fields, with_vectors=False)
            out.extend(points)
            if offset is None:
                return out

    def existing_hash(self, document_name: str) -> str | None:
        points, _ = self.client.scroll(self.collection, scroll_filter=_doc_filter(document_name), limit=1,
                                       with_payload=["content_hash"], with_vectors=False)
        return points[0].payload.get("content_hash") if points else None

    def chunk_ids(self, document_name: str) -> set[str]:
        return {p.payload["chunk_id"] for p in self._scroll(_doc_filter(document_name), ["chunk_id"])}

    def upsert(self, items: list[tuple[list[float], dict[str, Any]]]) -> None:
        points = [qm.PointStruct(id=point_id(payload["chunk_id"]), vector=vec, payload=payload)
                  for vec, payload in items]
        self.client.upsert(self.collection, points=points, wait=True)

    def delete_chunks(self, chunk_ids: set[str]) -> None:
        if chunk_ids:
            self.client.delete(self.collection, points_selector=qm.PointIdsList(
                points=[point_id(c) for c in chunk_ids]), wait=True)

    def delete_document(self, document_name: str) -> None:
        self.client.delete(self.collection, points_selector=qm.FilterSelector(filter=_doc_filter(document_name)),
                           wait=True)

    def search(self, vector: list[float], limit: int, threshold: float) -> list[tuple[dict[str, Any], float]]:
        res = self.client.query_points(self.collection, query=vector, limit=limit, score_threshold=threshold,
                                       with_payload=True)
        hits = [(p.payload, float(p.score)) for p in res.points]
        return sorted(hits, key=lambda h: h[1], reverse=True)

    def chunks_per_document(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for p in self._scroll(None, ["document_name"]):
            name = p.payload["document_name"]
            counts[name] = counts.get(name, 0) + 1
        return dict(sorted(counts.items()))

    def points_count(self) -> int:
        return int(self.client.count(self.collection, exact=True).count)


def unavailable() -> ApiError:
    return ApiError(502, "VECTOR_DB_UNAVAILABLE", "The vector database is unavailable")


_store: VectorStore | None = None


def get_store() -> VectorStore:
    global _store
    if _store is None:
        client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key, timeout=10,
                              check_compatibility=False)
        _store = VectorStore(client, settings.qdrant_collection, settings.embedding_dimensions)
    return _store


def set_store(store: VectorStore | None) -> None:
    global _store
    _store = store


def wait_for_qdrant(seconds: float = 30.0) -> None:
    """Retry ensure_collection for ~30 s; a dimension mismatch (CollectionMismatch) fails startup."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            get_store().ensure_collection()
            return
        except CollectionMismatch:
            raise
        except Exception as exc:  # noqa: BLE001
            if time.monotonic() >= deadline:
                log_warn("qdrant unavailable at startup", reason=type(exc).__name__)
                return
            time.sleep(1)
