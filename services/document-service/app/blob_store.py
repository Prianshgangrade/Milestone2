"""Blob storage abstraction: AzureBlobStore (real) and FakeBlobStore (tests).

Props dict shape: {"name", "size_bytes", "content_type", "last_modified" (datetime), "etag"}.
Errors: missing blob -> ApiError 404 DOCUMENT_NOT_FOUND; anything else -> 502 BLOB_STORAGE_UNAVAILABLE.
"""
from __future__ import annotations

import os
import threading
from datetime import datetime, timezone

from .core import ApiError, log_error, log_warn

def not_found() -> ApiError:
    return ApiError(404, "DOCUMENT_NOT_FOUND", "Document not found")


def _unavailable() -> ApiError:
    return ApiError(502, "BLOB_STORAGE_UNAVAILABLE", "Blob storage is unavailable")


def container_name() -> str:
    return os.getenv("AZURE_STORAGE_CONTAINER", "bank-policies")


def connection_string() -> str | None:
    """The configured connection string, or None when unset or a "<...>" placeholder."""
    cs = (os.getenv("AZURE_STORAGE_CONNECTION_STRING") or "").strip()
    if not cs or (cs.startswith("<") and cs.endswith(">")):
        return None
    return cs


def config_ok() -> bool:
    """Health check: set, not a placeholder, and parses. No network call."""
    cs = connection_string()
    if cs is None:
        return False
    from azure.storage.blob import BlobServiceClient
    BlobServiceClient.from_connection_string(cs)
    return True


class BlobStore:
    def ensure(self) -> None: ...
    def list(self) -> list[dict]: raise NotImplementedError
    def get(self, name: str) -> tuple[bytes, dict]: raise NotImplementedError
    def put(self, name: str, data: bytes, content_type: str) -> tuple[dict, bool]: raise NotImplementedError
    def delete(self, name: str) -> None: raise NotImplementedError


class AzureBlobStore(BlobStore):
    def __init__(self, conn_str: str, container: str):
        from azure.storage.blob import BlobServiceClient
        svc = BlobServiceClient.from_connection_string(
            conn_str, connection_timeout=5, read_timeout=30, retry_total=2)
        self._container = svc.get_container_client(container)
        self._ready = False
        self._lock = threading.Lock()

    def ensure(self) -> None:
        """Create the container (private access) if missing, once."""
        from azure.core.exceptions import ResourceExistsError
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            try:
                self._container.create_container()
            except ResourceExistsError:
                pass
            self._ready = True

    def _call(self, fn):
        from azure.core.exceptions import ResourceNotFoundError
        try:
            self.ensure()
            return fn()
        except ResourceNotFoundError as exc:
            raise not_found() from exc
        except ApiError:
            raise
        except Exception as exc:  # noqa: BLE001 - any Azure/network failure
            log_error("blob storage call failed", reason=type(exc).__name__)
            raise _unavailable() from exc

    @staticmethod
    def _props(p) -> dict:
        return {"name": p.name, "size_bytes": p.size,
                "content_type": p.content_settings.content_type if p.content_settings else None,
                "last_modified": p.last_modified, "etag": p.etag}

    def list(self) -> list[dict]:
        return self._call(lambda: [self._props(b) for b in self._container.list_blobs()])

    def get(self, name: str) -> tuple[bytes, dict]:
        def _get():
            dl = self._container.get_blob_client(name).download_blob()
            return dl.readall(), self._props(dl.properties)
        return self._call(_get)

    def put(self, name: str, data: bytes, content_type: str) -> tuple[dict, bool]:
        from azure.storage.blob import ContentSettings

        def _put():
            client = self._container.get_blob_client(name)
            replaced = client.exists()
            res = client.upload_blob(data, overwrite=True,
                                     content_settings=ContentSettings(content_type=content_type))
            return ({"name": name, "size_bytes": len(data), "content_type": content_type,
                     "last_modified": res.get("last_modified"), "etag": res.get("etag")}, replaced)
        return self._call(_put)

    def delete(self, name: str) -> None:
        self._call(lambda: self._container.get_blob_client(name).delete_blob())


class FakeBlobStore(BlobStore):
    """In-memory store for tests."""

    def __init__(self):
        self.blobs: dict[str, tuple[bytes, dict]] = {}
        self._n = 0

    def list(self) -> list[dict]:
        return [p for _, p in self.blobs.values()]

    def get(self, name: str) -> tuple[bytes, dict]:
        if name not in self.blobs:
            raise not_found()
        return self.blobs[name]

    def put(self, name: str, data: bytes, content_type: str) -> tuple[dict, bool]:
        self._n += 1
        replaced = name in self.blobs
        props = {"name": name, "size_bytes": len(data), "content_type": content_type,
                 "last_modified": datetime.now(timezone.utc).replace(microsecond=0),
                 "etag": f'"0x{self._n:016X}"'}
        self.blobs[name] = (data, props)
        return props, replaced

    def delete(self, name: str) -> None:
        if self.blobs.pop(name, None) is None:
            raise not_found()


# ----------------------------------------------------------------------------- provider
_store: BlobStore | None = None


def set_store(store: BlobStore | None) -> None:
    global _store
    _store = store


def get_store() -> BlobStore:
    global _store
    if _store is None:
        cs = connection_string()
        if cs is None:
            log_error("blob storage not configured")
            raise _unavailable()
        try:
            _store = AzureBlobStore(cs, container_name())
        except Exception as exc:  # noqa: BLE001 - malformed connection string
            log_error("blob storage client init failed", reason=type(exc).__name__)
            raise _unavailable() from exc
    return _store


def warm_up() -> None:
    """Best-effort container creation at startup; never raises."""
    try:
        get_store().ensure()
    except Exception as exc:  # noqa: BLE001
        log_warn("blob container check skipped at startup", reason=type(exc).__name__)
