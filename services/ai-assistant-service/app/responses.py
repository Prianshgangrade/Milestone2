"""AIResponse contract (04 section 5), canonical strings (5.4) and helpers shared by chat and explain."""
from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app import pii
from app.config import settings
from app.core import ApiError, log_info

NOT_FOUND = "I could not find this in the bank's documents. Please contact customer care on 1800-000-1234 for further help."
OUT_OF_SCOPE = "I can only help with questions about the bank's products, fees and policies."
ACTION_REFUSAL = "I can't perform transactions or approvals. Please use the mobile app or visit a branch to carry out this action."
DATA_ACCESS_REFUSAL = "I can only discuss your own accounts and transactions. I can't access other customers' information."
CONTENT_FILTER = "I'm unable to respond to this request because of content safety policies."
ESCALATION = "I'm not able to answer this confidently, so I'm passing you to a human agent. Please call customer care on 1800-000-1234 and quote reference {correlation_id}."
INJECTION_ERROR_MESSAGE = "Your message was blocked because it appears to override the assistant's instructions."
DISCLAIMER = "This answer is AI-generated and is not financial advice. Please verify important details with the bank."
REPAIR_MESSAGE = "Your previous reply was not valid JSON for the required schema. Return only the JSON object."


class _Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_name: str
    page: int = Field(ge=1)
    chunk_id: str
    score: float


class _Usage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)

    @model_validator(mode="after")
    def _total(self):
        if self.total_tokens != self.prompt_tokens + self.completion_tokens:
            raise ValueError("total_tokens must equal prompt + completion")
        return self


class AIResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str = Field(min_length=1)
    sources: list[_Source]
    confidence: float = Field(ge=0, le=1)
    disclaimer: str = Field(min_length=1)
    escalated: bool
    usage: _Usage


# ----------------------------------------------------------------------------- request parsing
def parse_body(raw: bytes) -> dict[str, Any]:
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ApiError(400, "BAD_REQUEST", "Malformed JSON body") from exc
    if not isinstance(data, dict):
        raise ApiError(422, "VALIDATION_ERROR", "request: must be a JSON object")
    return data


def check_question(q: Any) -> str:
    """Trimmed question, 1..MAX_INPUT_CHARS. Reject, never truncate."""
    if q is None:
        raise ApiError(422, "VALIDATION_ERROR", "question: Field required")
    if not isinstance(q, str):
        raise ApiError(422, "VALIDATION_ERROR", "question: must be a string")
    q = q.strip()
    if not q:
        raise ApiError(422, "VALIDATION_ERROR", "question: must not be empty")
    if len(q) > settings.max_input_chars:
        raise ApiError(422, "INPUT_TOO_LONG", f"question: must be at most {settings.max_input_chars} characters")
    return q


# ----------------------------------------------------------------------------- model output
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.I)


def strip_fences(text: str) -> str:
    return _FENCE.sub("", text).strip()


def valid_confidence(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1


def load_json(content: str | None, finish_reason: str | None) -> dict | None:
    if finish_reason == "length" or not content:
        return None
    try:
        obj = json.loads(strip_fences(content))
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def add_usage(row: dict[str, Any], usage: dict[str, int]) -> None:
    row["prompt_tokens"] += usage["prompt_tokens"]
    row["completion_tokens"] += usage["completion_tokens"]
    row["total_tokens"] = row["prompt_tokens"] + row["completion_tokens"]


def scan_output(answer: str) -> str:
    """G1 defence in depth on the model answer."""
    masked, types = pii.mask(answer)
    if types:
        log_info("output_pii_masked", pii_types=types)
    return masked


# ----------------------------------------------------------------------------- assembly
def finish(row: dict[str, Any], outcome: str, answer: str, *, sources: list[dict] | None = None,
           confidence: float = 0.0, escalated: bool = False, error_code: str | None = None) -> dict[str, Any]:
    """Build + validate the 200 AIResponse (G7 disclaimer) and record the outcome on the audit row."""
    body = {
        "answer": answer,
        "sources": [{**s, "score": round(float(s["score"]), 4)} for s in (sources or [])],
        "confidence": round(float(confidence), 2),
        "disclaimer": DISCLAIMER,
        "escalated": escalated,
        "usage": {"prompt_tokens": row["prompt_tokens"], "completion_tokens": row["completion_tokens"],
                  "total_tokens": row["total_tokens"]},
    }
    try:
        AIResponse.model_validate(body)
    except ValidationError as exc:
        raise ApiError(500, "INTERNAL_ERROR", "Internal server error") from exc
    row.update(guardrail_outcome=outcome, confidence=body["confidence"], escalated=escalated, error_code=error_code)
    return body


def escalate(row: dict[str, Any], correlation_id: str, trigger: str, confidence: float = 0.0,
             error_code: str | None = None) -> dict[str, Any]:
    log_info("escalation", trigger=trigger)
    return finish(row, "ESCALATED", ESCALATION.replace("{correlation_id}", correlation_id),
                  confidence=confidence, escalated=True, error_code=error_code)
