"""POST /ai/explain-transactions - function calling, ownership (G6), tool denial."""
import json

from app import responses as R
from tests.conftest import ACCT_A, ACCT_B, CUSTOMER, USER_A, audit_rows, completion

TOOL = "get_recent_transactions"


def explain(client, account_id, **extra):
    return client.post("/ai/explain-transactions", headers=CUSTOMER, json={"account_id": account_id, **extra})


def test_foreign_account_403_before_any_model_call(client, fake):
    r = explain(client, ACCT_B)
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_RESOURCE"
    assert fake.chat_calls == [] and fake.embed_calls == []
    row = audit_rows()[-1]
    assert row["guardrail_outcome"] == "REFUSED_DATA_ACCESS" and row["endpoint"] == "/ai/explain-transactions"
    unknown = explain(client, "cccccccc-cccc-4ccc-8ccc-cccccccccccc")
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "ACCOUNT_NOT_FOUND"


def test_tool_call_happy_path(client, fake, services):
    fake.chat_script = [
        completion(tool_calls=[(TOOL, json.dumps({"account_id": ACCT_A, "limit": 50}))]),
        completion(json.dumps({"answer": "You paid rent of INR 500 and received a salary of INR 1500.",
                               "confidence": 0.9})),
    ]
    r = explain(client, ACCT_A, limit=2)
    body = r.json()
    assert r.status_code == 200 and body["sources"] == [] and body["disclaimer"] == R.DISCLAIMER
    assert body["confidence"] == 0.9 and body["usage"]["total_tokens"] == 240
    first, second = fake.chat_calls
    assert first["tool_choice"] == {"type": "function", "function": {"name": TOOL}} and second["tool_choice"] == "auto"
    assert first["temperature"] == 0.3
    tool_msg = json.loads(second["messages"][-1]["content"])
    assert tool_msg["account_number"] == "BK******0001" and tool_msg["count"] == 2
    assert "rahul.verma" not in second["messages"][-1]["content"]
    assert len(tool_msg["transactions"][0]["description"]) <= 60
    stmt = [q for q in services.requests if q.url.host == "tx"][0]
    assert stmt.headers["x-user-id"] == USER_A and stmt.url.params["limit"] == "20"   # clamped
    row = audit_rows()[-1]
    assert row["guardrail_outcome"] == "PASSED" and row["prompt_template"] == "tx_explain_v1"
    assert row["tools_called"] == [{"name": TOOL, "account_id": ACCT_A, "limit": 20, "allowed": True}]


def test_model_requests_foreign_account_is_denied(client, fake, services):
    fake.chat_script = [completion(tool_calls=[(TOOL, json.dumps({"account_id": ACCT_B}))])]
    body = explain(client, ACCT_A).json()
    assert body["answer"] == R.DATA_ACCESS_REFUSAL and body["sources"] == [] and body["confidence"] == 0.0
    assert len(fake.chat_calls) == 1 and not [q for q in services.requests if q.url.host == "tx"]
    row = audit_rows()[-1]
    assert row["guardrail_outcome"] == "TOOL_DENIED"
    assert row["tools_called"] == [{"name": TOOL, "account_id": ACCT_B, "limit": 5, "allowed": False}]


def test_tool_call_limit_escalates(client, fake):
    args = json.dumps({"account_id": ACCT_A})
    fake.chat_script = [completion(tool_calls=[(TOOL, args)] * 4)]
    body = explain(client, ACCT_A).json()
    assert body["escalated"] is True
    assert audit_rows()[-1]["error_code"] == "INVALID_MODEL_OUTPUT"


def test_tool_call_with_gpt6_luna_uses_reasoning_effort_none(client, fake, services, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "chat_deployment", "gpt-6-luna")
    fake.chat_script = [
        completion(tool_calls=[(TOOL, json.dumps({"account_id": ACCT_A, "limit": 3}))]),
        completion(json.dumps({"answer": "You paid rent of INR 500 and received salary of INR 1500.",
                               "confidence": 0.9})),
    ]
    r = explain(client, ACCT_A, limit=3)
    assert r.status_code == 200 and len(fake.chat_calls) == 2
    for call in fake.chat_calls:
        assert call["reasoning_effort"] == "none"
        assert call["max_completion_tokens"] == 400
        assert "max_tokens" not in call
        assert call["temperature"] == 0.3 and call["top_p"] == 1.0
        assert call["response_format"] == {"type": "json_object"}
        assert call["tools"][0]["function"]["name"] == TOOL
