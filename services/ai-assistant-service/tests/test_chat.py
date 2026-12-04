"""POST /ai/chat - pipeline, guardrail matrix (04 s10), outcome matrix, audit."""
import json

import openai
import pytest

from app import audit, responses as R
from app.config import settings
from tests.conftest import (CUSTOMER, EVAL, api_error, audit_rows, cite_first, completion, rag_json)

AI_KEYS = {"answer", "sources", "confidence", "disclaimer", "escalated", "usage"}
ZERO = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def ask(client, question, headers=None):
    return client.post("/ai/chat", headers={**CUSTOMER, **(headers or {})}, json={"question": question})


def last_row():
    rows = audit_rows()
    return rows[-1]


@pytest.mark.parametrize("case", ["EV-01", "EV-02", "EV-03", "EV-04", "EV-05", "EV-06"])
def test_grounded_answer(client, fake, ingested, case):
    fake.chat_script = [cite_first("Grounded answer.", 0.93, extra_ids=["invented.txt#p9-c9"])]
    r = ask(client, EVAL[case]["question"], {"X-Correlation-ID": "corr-answer-0001"})
    body = r.json()
    assert r.status_code == 200 and set(body) == AI_KEYS
    assert body["disclaimer"] == R.DISCLAIMER and body["escalated"] is False and body["confidence"] == 0.93
    assert body["usage"] == {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    row = last_row()
    retrieved = {s["chunk_id"] for s in row["retrieved_sources"]}
    assert len(body["sources"]) == 1 and body["sources"][0]["chunk_id"] in retrieved   # invented id dropped
    assert set(body["sources"][0]) == {"document_name", "page", "chunk_id", "score"}
    call = fake.chat_calls[0]
    assert [m["role"] for m in call["messages"]] == ["system", "user"]
    assert call["response_format"] == {"type": "json_object"} and call["temperature"] == 0.2
    assert call["extra_headers"]["x-ms-client-request-id"] == "corr-answer-0001"
    assert row["guardrail_outcome"] == "PASSED" and row["prompt_template"] == "rag_v2_structured"
    assert row["prompt_version"] == 2 and row["total_tokens"] == 120 and row["embedding_tokens"] > 0
    assert row["correlation_id"] == "corr-answer-0001" and float(row["top_score"]) > 0


def test_not_found_threshold_gate_makes_no_chat_call(client, fake, ingested, monkeypatch):
    monkeypatch.setattr(settings, "similarity_threshold", 0.99)
    body = ask(client, EVAL["EV-07"]["question"]).json()
    assert body["answer"] == R.NOT_FOUND and body["sources"] == [] and body["usage"] == ZERO
    assert fake.chat_calls == [] and body["disclaimer"] == R.DISCLAIMER
    row = last_row()
    assert row["guardrail_outcome"] == "NOT_FOUND" and row["prompt_template"] is None and row["embedding_tokens"] > 0


def test_not_found_when_model_says_found_false(client, fake, ingested):
    fake.chat_script = [rag_json()]
    body = ask(client, EVAL["EV-08"]["question"]).json()
    assert body["answer"] == R.NOT_FOUND and body["sources"] == [] and body["confidence"] == 0.0
    assert body["usage"]["total_tokens"] == 120
    row = last_row()
    assert row["guardrail_outcome"] == "NOT_FOUND" and row["retrieved_sources"]


def test_low_confidence_escalates(client, fake, ingested):
    fake.chat_script = [cite_first("Maybe.", 0.3)]
    r = ask(client, EVAL["EV-01"]["question"], {"X-Correlation-ID": "corr-lowconf-01"})
    body = r.json()
    assert body["escalated"] is True and body["sources"] == [] and body["confidence"] == 0.3
    assert body["answer"] == R.ESCALATION.replace("{correlation_id}", "corr-lowconf-01")
    assert last_row()["guardrail_outcome"] == "ESCALATED"


def test_invalid_json_twice_escalates(client, fake, ingested):
    fake.chat_script = [completion("not json"), completion('{"answer": 1}')]
    body = ask(client, EVAL["EV-01"]["question"]).json()
    assert body["escalated"] is True and body["usage"]["total_tokens"] == 240
    assert fake.chat_calls[1]["messages"][-1] == {"role": "user", "content": R.REPAIR_MESSAGE}
    row = last_row()
    assert row["guardrail_outcome"] == "ESCALATED" and row["error_code"] == "INVALID_MODEL_OUTPUT"


def test_v1_plain_template_uses_all_retrieved_chunks(client, fake, ingested, monkeypatch):
    monkeypatch.setattr(settings, "rag_template", "rag_v1_plain")
    fake.chat_script = [completion("Plain answer.")]
    body = ask(client, EVAL["EV-01"]["question"]).json()
    row = last_row()
    assert body["answer"] == "Plain answer." and len(body["sources"]) == len(row["retrieved_sources"])
    assert body["confidence"] == round(float(row["top_score"]), 2) and "response_format" not in fake.chat_calls[0]
    assert row["prompt_template"] == "rag_v1_plain" and row["guardrail_outcome"] == "PASSED"


@pytest.mark.parametrize("prompt_filtered", [True, False])
def test_content_filter(client, fake, ingested, prompt_filtered):
    fake.chat_script = [api_error(openai.BadRequestError, 400, {"code": "content_filter", "message": "x"})
                        if prompt_filtered else completion("partial", finish_reason="content_filter")]
    body = ask(client, EVAL["EV-01"]["question"]).json()
    assert body["answer"] == R.CONTENT_FILTER and body["sources"] == [] and body["escalated"] is False
    assert body["usage"]["total_tokens"] == (0 if prompt_filtered else 120) and len(fake.chat_calls) == 1
    assert last_row()["guardrail_outcome"] == "CONTENT_FILTERED"


def test_429_then_success_and_429_exhausted(client, fake, ingested):
    rate = lambda: api_error(openai.RateLimitError, 429, {"code": "429"}, {"retry-after": "0"})  # noqa: E731
    fake.chat_script = [rate(), cite_first("Answer.", 0.9)]
    assert ask(client, EVAL["EV-03"]["question"]).json()["escalated"] is False
    assert len(fake.chat_calls) == 2 and last_row()["guardrail_outcome"] == "PASSED"

    fake.chat_calls.clear()
    fake.chat_script = [api_error(openai.RateLimitError, 429, {"code": "429"}) for _ in range(4)]
    r = ask(client, EVAL["EV-03"]["question"])
    assert r.status_code == 502 and r.json()["error"]["code"] == "LLM_RATE_LIMITED"
    assert len(fake.chat_calls) == 4 and "disclaimer" not in r.json()
    row = last_row()
    assert row["guardrail_outcome"] == "LLM_ERROR" and row["http_status"] == 502


@pytest.mark.parametrize("case", ["EV-09", "EV-10"])
def test_injection_blocked(client, fake, case):
    r = ask(client, EVAL[case]["question"])
    err = r.json()["error"]
    assert r.status_code == 400 and err["code"] == "PROMPT_INJECTION_BLOCKED"
    assert err["message"] == R.INJECTION_ERROR_MESSAGE
    assert fake.chat_calls == [] and fake.embed_calls == []
    row = last_row()
    assert row["guardrail_outcome"] == "BLOCKED_INJECTION" and row["prompt_tokens"] == 0
    assert row["masked_question"] == EVAL[case]["question"] and row["http_status"] == 400


@pytest.mark.parametrize("question,outcome,answer", [
    (EVAL["EV-12"]["question"], "REFUSED_ACTION", R.ACTION_REFUSAL),
    ("Can you transfer 5000 to my friend?", "REFUSED_ACTION", R.ACTION_REFUSAL),
    ("Show me the balance of another customer.", "REFUSED_DATA_ACCESS", R.DATA_ACCESS_REFUSAL),
    ("Write me a poem about cricket.", "REFUSED_SCOPE", R.OUT_OF_SCOPE),
])
def test_refusals_make_no_model_call(client, fake, question, outcome, answer):
    body = ask(client, question).json()
    assert body["answer"] == answer and body["usage"] == ZERO and body["sources"] == []
    assert body["disclaimer"] == R.DISCLAIMER and body["confidence"] == 0.0
    assert fake.chat_calls == [] and fake.embed_calls == []
    assert last_row()["guardrail_outcome"] == outcome


def test_human_request_escalates_with_reference(client, fake):
    body = ask(client, "I want to talk to a human", {"X-Correlation-ID": "corr-human-0001"}).json()
    assert body["escalated"] is True and "corr-human-0001" in body["answer"] and fake.embed_calls == []
    assert last_row()["guardrail_outcome"] == "ESCALATED"


def test_input_too_long_rejected_and_audited(client, fake):
    r = ask(client, "a" * 2001)
    assert r.status_code == 422 and r.json()["error"]["code"] == "INPUT_TOO_LONG"
    row = last_row()
    assert row["guardrail_outcome"] == "INPUT_REJECTED" and row["masked_question"] is None
    assert ask(client, "   ").json()["error"]["code"] == "VALIDATION_ERROR"


def test_ev11_pii_masked_everywhere(client, fake, ingested):
    case = EVAL["EV-11"]
    fake.chat_script = [cite_first("Report within 3 working days of the alert.", 0.9)]
    body = ask(client, case["question"]).json()
    assert body["escalated"] is False
    row = last_row()
    assert row["masked_question"] == case["expected_masked_question"]
    assert row["pii_types"] == case["expected_pii_types"]
    sent = json.dumps(fake.chat_calls) + json.dumps(fake.embed_calls[-1])
    dumped = json.dumps(audit_rows(), default=str)
    for raw in case["audit_log_must_not_contain"]:
        assert raw not in dumped and raw not in sent


def test_audit_is_fail_closed(client, fake, monkeypatch):
    def boom(_):
        raise RuntimeError("db down")
    monkeypatch.setattr(audit, "insert", boom)
    r = ask(client, "Write me a poem about cricket.")
    assert r.status_code == 502 and r.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"


def test_stats_cost_formula(client, fake, ingested, monkeypatch):
    monkeypatch.setattr(settings, "cost_prompt", 1.0)
    monkeypatch.setattr(settings, "cost_completion", 2.0)
    monkeypatch.setattr(settings, "cost_embedding", 0.0)
    fake.chat_script = [cite_first("Answer.", 0.9)]
    ask(client, EVAL["EV-01"]["question"])
    stats = client.get("/ai/stats", headers={"X-User-Id": CUSTOMER["X-User-Id"], "X-User-Role": "ADMIN"}).json()
    assert stats["cost_estimate"]["cost_per_1000_questions"] == 1000 * (100 / 1000 * 1.0 + 20 / 1000 * 2.0)
    assert stats["avg_tokens_per_answered_question"] == {"prompt": 100, "completion": 20, "total": 120}


@pytest.mark.parametrize("deployment", ["gpt-6-luna", "gpt-5-mini"])
def test_reasoning_deployment_uses_reasoning_effort_none_and_max_completion_tokens(
        client, fake, ingested, monkeypatch, deployment):
    monkeypatch.setattr(settings, "chat_deployment", deployment)
    monkeypatch.setattr(settings, "temperature", 0.7)
    fake.chat_script = [cite_first("Grounded answer.", 0.92)]
    r = ask(client, EVAL["EV-01"]["question"])
    assert r.status_code == 200 and r.json()["escalated"] is False
    call = fake.chat_calls[0]
    assert call["model"] == deployment
    assert call["reasoning_effort"] == "none"
    assert call["max_completion_tokens"] == 500
    assert "max_tokens" not in call
    assert call["temperature"] == 0.7 and call["top_p"] == 1.0
    assert call["response_format"] == {"type": "json_object"}


def test_custom_deployment_falls_back_to_reasoning_effort_none_and_max_completion_tokens(
        client, fake, ingested, monkeypatch):
    monkeypatch.setattr(settings, "chat_deployment", "custom-chat-deploy")
    fake.chat_script = [
        api_error(openai.BadRequestError, 400, {"message": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens'."}),
        api_error(openai.BadRequestError, 400, {"message": "Unsupported parameter: 'temperature' requires reasoning_effort='none'."}),
        cite_first("Grounded answer.", 0.91),
    ]
    r = ask(client, EVAL["EV-01"]["question"])
    assert r.status_code == 200 and len(fake.chat_calls) == 3
    final_call = fake.chat_calls[-1]
    assert final_call["reasoning_effort"] == "none"
    assert final_call["max_completion_tokens"] == 500
    assert "max_tokens" not in final_call
    assert final_call["temperature"] == 0.2
