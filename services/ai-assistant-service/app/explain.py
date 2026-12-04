"""POST /ai/explain-transactions - function calling with get_recent_transactions (04 section 6)."""
from __future__ import annotations

import json
import uuid
from typing import Any

from app import chat, clients, llm, pii, prompts
from app import responses as R
from app.config import settings
from app.core import ApiError, log_warn

TOOL_NAME = "get_recent_transactions"
DEFAULT_QUESTION = "Explain these transactions in plain language."
MAX_TOOL_EXECUTIONS = 3
FORCED_CHOICE = {"type": "function", "function": {"name": TOOL_NAME}}


def _is_uuid(v: Any) -> bool:
    try:
        uuid.UUID(v)
        return isinstance(v, str)
    except (TypeError, ValueError, AttributeError):
        return False


def _same(a: Any, b: str) -> bool:
    return _is_uuid(a) and uuid.UUID(a) == uuid.UUID(b)


def _validate_request(data: dict[str, Any]) -> tuple[str, int, str]:
    account_id = data.get("account_id")
    if not _is_uuid(account_id):
        raise ApiError(422, "VALIDATION_ERROR", "account_id: must be a valid UUID")
    limit = data.get("limit", 5)
    limit = 5 if limit is None else limit
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 20:
        raise ApiError(422, "VALIDATION_ERROR", "limit: must be an integer between 1 and 20")
    q = data.get("question")
    if q is None or (isinstance(q, str) and not q.strip()):
        q = DEFAULT_QUESTION
    return account_id, limit, R.check_question(q)


def _tool_args(tc: dict[str, str]) -> tuple[str, int] | None:
    """Schema check of the model's arguments: UUID account_id, integer limit (clamped 1..20), no extra keys."""
    if tc["name"] != TOOL_NAME:
        return None
    try:
        args = json.loads(tc["arguments"] or "{}")
    except ValueError:
        return None
    if not isinstance(args, dict) or set(args) - {"account_id", "limit"} or not _is_uuid(args.get("account_id")):
        return None
    limit = args.get("limit", 5)
    if not isinstance(limit, int) or isinstance(limit, bool):
        return None
    return args["account_id"], max(1, min(20, limit))


def _mask_number(n: Any) -> Any:
    return n[:2] + "*" * (len(n) - 6) + n[-4:] if isinstance(n, str) and len(n) > 6 else n


def _description(d: Any) -> Any:
    return pii.mask(d)[0][:60] if isinstance(d, str) else None


def _tool_result(stmt: dict[str, Any]) -> dict[str, Any]:
    """Minimal fields only; account numbers masked; descriptions G1-masked and cut to 60 chars."""
    items = stmt.get("items") or []
    return {
        "account_id": stmt.get("account_id"), "account_number": _mask_number(stmt.get("account_number")),
        "currency": stmt.get("currency"), "count": len(items),
        "transactions": [{"date": i.get("date"), "type": i.get("type"), "direction": i.get("direction"),
                          "amount": i.get("amount"), "running_balance": i.get("running_balance"),
                          "description": _description(i.get("description")),
                          "counterparty": i.get("counterparty_account_number")} for i in items],
    }


def _execute(row: dict[str, Any], tc: dict[str, str], user_id: str, identity: dict[str, str]) -> dict | None:
    """Validate, authorise (authoritative ownership check), fetch. None = denial."""
    entry = {"name": TOOL_NAME, "account_id": None, "limit": None, "allowed": False}
    row["tools_called"].append(entry)
    args = _tool_args(tc)
    if args is None:
        log_warn("tool_denied", reason="invalid_arguments")
        return None
    entry["account_id"], entry["limit"] = args
    account = clients.get_account(args[0])
    if account is None or not _same(account.get("owner_user_id"), user_id):
        log_warn("tool_denied", reason="not_owner")          # missing and foreign look the same
        return None
    resp = clients.get_statement(args[0], args[1], identity)
    if resp.status_code in (403, 404):
        log_warn("tool_denied", reason="statement_refused")
        return None
    if resp.status_code != 200:
        raise ApiError(502, "UPSTREAM_UNAVAILABLE", "A dependent service is unavailable")
    entry["allowed"] = True
    return _tool_result(resp.json())


def _parse(res: llm.ChatResult) -> dict | None:
    obj = R.load_json(res.content, res.finish_reason)
    if obj is None or not isinstance(obj.get("answer"), str) or not obj["answer"].strip():
        return None
    return obj if R.valid_confidence(obj.get("confidence")) else None


def run(row: dict[str, Any], raw_body: bytes, correlation_id: str, user_id: str,
        identity: dict[str, str]) -> dict[str, Any]:
    account_id, limit, question = _validate_request(R.parse_body(raw_body))
    masked, early = chat.mask_and_guard(row, question, correlation_id, human=False, scope=False)
    if early is not None:
        return early
    # Pre-check before any model call: 404 unknown, 403 foreign.
    account = clients.get_account(account_id)
    if account is None:
        raise ApiError(404, "ACCOUNT_NOT_FOUND", "Account not found")
    if not _same(account.get("owner_user_id"), user_id):
        row["guardrail_outcome"] = "REFUSED_DATA_ACCESS"
        raise ApiError(403, "FORBIDDEN_RESOURCE", "You do not have access to this account")

    t = prompts.load(settings.tx_template)
    mp = t.model_params
    temperature = settings.tx_temperature if settings.tx_temperature is not None else float(mp.get("temperature", 0.3))
    top_p = settings.top_p if settings.top_p is not None else float(mp.get("top_p", 1.0))
    max_tokens = settings.tx_max_output_tokens or int(mp.get("max_output_tokens", 400))
    row.update(prompt_template=t.id, prompt_version=t.version, model_deployment=settings.chat_deployment,
               temperature=temperature, top_p=top_p)
    messages = prompts.build_messages(t, {"account_id": account_id, "limit": limit, "question": masked})
    model = llm.get_llm()
    tool_choice: Any = FORCED_CHOICE
    executed, repaired = 0, False
    try:
        while True:
            res = model.chat(messages, temperature=temperature, top_p=top_p, max_tokens=max_tokens,
                             json_mode=t.response_format == "json_object", tools=t.tools, tool_choice=tool_choice)
            R.add_usage(row, res.usage)
            if res.tool_calls:
                if executed + len(res.tool_calls) > MAX_TOOL_EXECUTIONS:
                    return R.escalate(row, correlation_id, "invalid_output", error_code="INVALID_MODEL_OUTPUT")
                messages.append({"role": "assistant", "content": res.content, "tool_calls": [
                    {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}}
                    for tc in res.tool_calls]})
                for tc in res.tool_calls:
                    result = _execute(row, tc, user_id, identity)
                    if result is None:   # abort: nothing is fed back to the model
                        return R.finish(row, "TOOL_DENIED", R.DATA_ACCESS_REFUSAL)
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(result)})
                    executed += 1
                tool_choice = "auto"
                continue
            parsed = _parse(res)
            if parsed is None and not repaired:
                repaired = True
                if res.content:
                    messages.append({"role": "assistant", "content": res.content})
                messages.append({"role": "user", "content": R.REPAIR_MESSAGE})
                continue
            if parsed is None:
                return R.escalate(row, correlation_id, "invalid_output", error_code="INVALID_MODEL_OUTPUT")
            break
    except llm.ContentFiltered as cf:
        R.add_usage(row, cf.usage)
        return R.finish(row, "CONTENT_FILTERED", R.CONTENT_FILTER)
    return R.finish(row, "PASSED", R.scan_output(parsed["answer"]), confidence=float(parsed["confidence"]))
