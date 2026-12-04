import os

import pytest

os.environ["SERVICE_NAME"] = "document-service"
os.environ["AZURE_STORAGE_CONTAINER"] = "bank-policies"
os.environ["DOCUMENT_MAX_UPLOAD_MB"] = "1"
os.environ["DOCUMENT_ALLOWED_EXTENSIONS"] = ".pdf,.docx,.txt,.md"
os.environ["AZURE_STORAGE_CONNECTION_STRING"] = (
    "DefaultEndpointsProtocol=https;AccountName=test;AccountKey=dGVzdA==;EndpointSuffix=core.windows.net")

from fastapi.testclient import TestClient  # noqa: E402

from app import blob_store  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def store():
    fake = blob_store.FakeBlobStore()
    blob_store.set_store(fake)
    yield fake
    blob_store.set_store(None)


@pytest.fixture()
def client(store):
    return TestClient(app)
