"""AI audit log (04 section 9, 03 section 6): one row per request (fail-closed), listing and stats."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable

from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb

from app import db, vectors
from app.config import settings
from app.core import ApiError, error_response, log_error, logger, now_iso

COLUMNS = ["audit_id", "created_at", "correlation_id", "user_id", "user_role", "endpoint", "masked_question",
           "pii_types", "prompt_template", "prompt_version", "model_deployment", "embedding_deployment",
           "temperature", "top_p", "prompt_tokens", "completion_tokens", "total_tokens", "embedding_tokens",
           "retrieved_sources", "top_score", "guardrail_outcome", "confidence", "escalated", "tools_called",
           "http_status", "error_code", "latency_ms"]
_INSERT_COLS = COLUMNS[2:]
_JSON_COLS = {"retrieved_sources", "tools_called"}


def new_row(correlation_id: str, user_id: str, role: str, endpoint: str) -> dict[str, Any]:
    return {"correlation_id": correlation_id, "user_id": user_id, "user_role": role, "endpoint": endpoint,
            "masked_question": None, "pii_types": [], "prompt_template": None, "prompt_version": None,
            "model_deployment": None, "embedding_deployment": None, "temperature": None, "top_p": None,
            "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "embedding_tokens": 0,
            "retrieved_sources": [], "top_score": None, "guardrail_outcome": None, "confidence": None,
            "escalated": False, "tools_called": [], "http_status": 200, "error_code": None, "latency_ms": 0}


def insert(row: dict[str, Any]) -> None:
    values = [Jsonb(row[c]) if c in _JSON_COLS else row[c] for c in _INSERT_COLS]
    sql = (f"INSERT INTO ai_audit_log ({', '.join(_INSERT_COLS)}) "
           f"VALUES ({', '.join(['%s'] * len(_INSERT_COLS))})")
    with db.connect() as conn:
        conn.execute(sql, values)


def _default_outcome(status: int) -> str:
    if status in (400, 404, 422):
        return "INPUT_REJECTED"
    if status == 403:
        return "REFUSED_DATA_ACCESS"
    return "LLM_ERROR"


def run_audited(row: dict[str, Any], fn: Callable[[dict[str, Any]], dict[str, Any]]) -> JSONResponse:
    """Run a pipeline that fills `row`, then write exactly one audit row (fail-closed) and respond."""
    start = time.perf_counter()
    try:
        body = fn(row)
        status, response = 200, None
        row["guardrail_outcome"] = row["guardrail_outcome"] or "PASSED"
    except ApiError as exc:
        status, response = exc.status, error_response(exc.status, exc.code, exc.message)
        row["error_code"] = row["error_code"] or exc.code
        row["guardrail_outcome"] = row["guardrail_outcome"] or _default_outcome(status)
    except Exception:  # noqa: BLE001 - audited 500, never leak details
        logger.exception("unhandled error")
        status, response = 500, error_response(500, "INTERNAL_ERROR", "Internal server error")
        row["error_code"], row["guardrail_outcome"] = "INTERNAL_ERROR", row["guardrail_outcome"] or "LLM_ERROR"
    row["http_status"] = status
    row["latency_ms"] = round((time.perf_counter() - start) * 1000)
    try:
        insert(row)
    except Exception as exc:  # noqa: BLE001
        log_error("audit write failed", reason=type(exc).__name__)
        return error_response(502, "UPSTREAM_UNAVAILABLE", "The audit log is unavailable; request not completed")
    return response if response is not None else JSONResponse(body)


# ----------------------------------------------------------------------------- reads
def _num(v: Any) -> Any:
    return float(v) if isinstance(v, Decimal) else v


def _serialize(r: dict[str, Any]) -> dict[str, Any]:
    out = {c: _num(r[c]) for c in COLUMNS}
    out["created_at"] = r["created_at"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    out["user_id"] = str(r["user_id"])
    out["pii_types"] = list(r["pii_types"] or [])
    return out


def list_logs(limit: int, offset: int, user_id: str | None, outcome: str | None,
              date_from: date | None, date_to: date | None) -> dict[str, Any]:
    where, params = [], []
    if user_id:
        where.append("user_id = %s"); params.append(user_id)
    if outcome:
        where.append("guardrail_outcome = %s"); params.append(outcome)
    if date_from:
        where.append("created_at >= %s"); params.append(datetime.combine(date_from, datetime.min.time(), timezone.utc))
    if date_to:
        where.append("created_at < %s")
        params.append(datetime.combine(date_to + timedelta(days=1), datetime.min.time(), timezone.utc))
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    with db.connect() as conn:
        total = conn.execute(f"SELECT count(*) AS n FROM ai_audit_log {clause}", params).fetchone()["n"]
        rows = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM ai_audit_log {clause} "
                            f"ORDER BY created_at DESC, audit_id DESC LIMIT %s OFFSET %s",
                            [*params, limit, offset]).fetchall()
    return {"items": [_serialize(r) for r in rows], "total": total}


def stats() -> dict[str, Any]:
    with db.connect() as conn:
        tot = conn.execute(
            "SELECT count(*) AS n, coalesce(sum(prompt_tokens),0) AS p, coalesce(sum(completion_tokens),0) AS c, "
            "coalesce(sum(total_tokens),0) AS t, coalesce(sum(embedding_tokens),0) AS e, "
            "coalesce(avg(latency_ms),0) AS lat FROM ai_audit_log").fetchone()
        by = conn.execute("SELECT guardrail_outcome AS o, count(*) AS n FROM ai_audit_log "
                          "GROUP BY guardrail_outcome ORDER BY guardrail_outcome").fetchall()
        ans = conn.execute(
            "SELECT coalesce(avg(prompt_tokens),0) AS p, coalesce(avg(completion_tokens),0) AS c, "
            "coalesce(avg(total_tokens),0) AS t FROM ai_audit_log "
            "WHERE endpoint = '/ai/chat' AND guardrail_outcome = 'PASSED'").fetchone()
        cost = conn.execute(
            "SELECT coalesce(avg(prompt_tokens),0) AS p, coalesce(avg(completion_tokens),0) AS c, "
            "coalesce(avg(embedding_tokens),0) AS e FROM ai_audit_log "
            "WHERE endpoint = '/ai/chat' AND guardrail_outcome IN ('PASSED','NOT_FOUND','ESCALATED')").fetchone()
    s = settings
    per_1000 = 1000 * (float(cost["p"]) / 1000 * s.cost_prompt + float(cost["c"]) / 1000 * s.cost_completion
                       + float(cost["e"]) / 1000 * s.cost_embedding)
    try:
        store = vectors.get_store()
        store.ensure_collection()
        per_doc = store.chunks_per_document()
        points = store.points_count()
    except Exception as exc:  # noqa: BLE001
        raise vectors.unavailable() from exc
    return {
        "generated_at": now_iso(),
        "requests_total": tot["n"],
        "requests_by_outcome": {r["o"]: r["n"] for r in by},
        "tokens": {"prompt": int(tot["p"]), "completion": int(tot["c"]), "total": int(tot["t"]),
                   "embedding": int(tot["e"])},
        "avg_tokens_per_answered_question": {"prompt": round(float(ans["p"])), "completion": round(float(ans["c"])),
                                             "total": round(float(ans["t"]))},
        "latency_ms_avg": round(float(tot["lat"])),
        "cost_estimate": {"currency": "USD", "cost_per_1000_questions": round(per_1000, 4),
                          "prices_per_1k_tokens": {"prompt": s.cost_prompt, "completion": s.cost_completion,
                                                   "embedding": s.cost_embedding}},
        "vector_store": {"collection": store.collection, "points_count": points, "documents_count": len(per_doc),
                         "chunks_per_document": per_doc},
    }
