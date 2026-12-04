"""ai-assistant-service (:8007) - guarded RAG chat, transaction explanations, ingestion, audit (context/02 s10)."""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Depends, FastAPI, Query, Request
from starlette.concurrency import run_in_threadpool

from app import audit, chat, config, core, db, explain, ingest, prompts, vectors
from app import responses as R
from app.config import settings
from app.core import ApiError, correlation_id_var, current_user, forward_identity, require_admin


@asynccontextmanager
async def lifespan(_: FastAPI):
    config.check(settings)
    prompts.load(settings.rag_template)
    prompts.load(settings.tx_template)
    db.wait_for_db()
    vectors.wait_for_qdrant()
    yield


app = FastAPI(title="ai-assistant-service", lifespan=lifespan)
core.install(app)
core.add_health(app, {"database": db.ping, "qdrant": lambda: vectors.get_store().ping()})


def _row(user: tuple[str, str], endpoint: str) -> dict:
    return audit.new_row(correlation_id_var.get(), user[0], user[1], endpoint)


@app.post("/ai/chat")
async def ai_chat(request: Request, user: tuple[str, str] = Depends(current_user)):
    raw, row, cid = await request.body(), _row(user, "/ai/chat"), correlation_id_var.get()
    return await run_in_threadpool(audit.run_audited, row, lambda r: chat.run(r, raw, cid))


@app.post("/ai/explain-transactions")
async def ai_explain(request: Request, user: tuple[str, str] = Depends(current_user)):
    raw, row, cid = await request.body(), _row(user, "/ai/explain-transactions"), correlation_id_var.get()
    identity = forward_identity(request)
    return await run_in_threadpool(audit.run_audited, row,
                                   lambda r: explain.run(r, raw, cid, user[0], identity))


def _ingest(row: dict, raw: bytes, identity: dict) -> dict:
    data = R.parse_body(raw)
    name, force = data.get("document_name"), data.get("force", False)
    if name is not None and not isinstance(name, str):
        raise ApiError(422, "VALIDATION_ERROR", "document_name: must be a string or null")
    if not isinstance(force, bool):
        raise ApiError(422, "VALIDATION_ERROR", "force: must be a boolean")
    return ingest.run(row, name, force, identity)


@app.post("/ai/ingest")
async def ai_ingest(request: Request, user: tuple[str, str] = Depends(require_admin)):
    raw, row = await request.body(), _row(user, "/ai/ingest")
    identity = forward_identity(request)
    return await run_in_threadpool(audit.run_audited, row, lambda r: _ingest(r, raw, identity))


@app.get("/ai/audit-logs")
def ai_audit_logs(_: tuple[str, str] = Depends(require_admin),
                  limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                  user_id: uuid.UUID | None = Query(None), guardrail_outcome: str | None = Query(None),
                  date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to")):
    return audit.list_logs(limit, offset, str(user_id) if user_id else None, guardrail_outcome, date_from, date_to)


@app.get("/ai/stats")
def ai_stats(_: tuple[str, str] = Depends(require_admin)):
    return audit.stats()
