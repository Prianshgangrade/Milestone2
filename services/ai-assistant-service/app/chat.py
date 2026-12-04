"""POST /ai/chat - the 13-step guarded RAG pipeline (04 section 1)."""
from __future__ import annotations

from typing import Any

from app import guardrails, llm, pii, prompts, vectors
from app import responses as R
from app.config import settings
from app.core import ApiError, log_info, log_warn


def _guard(row: dict[str, Any], masked: str, correlation_id: str, *, human: bool, scope: bool) -> dict | None:
    """G2 block, escalation request, G3 action / data access / scope. Returns a response body or None."""
    norm = guardrails.normalize(masked)
    idx = guardrails.injection_index(norm)
    if idx is not None:
        log_warn("guardrail_blocked", guardrail="G2", pattern_index=idx)
        row["guardrail_outcome"] = "BLOCKED_INJECTION"
        raise ApiError(400, "PROMPT_INJECTION_BLOCKED", R.INJECTION_ERROR_MESSAGE)
    if human and guardrails.is_human_request(norm):
        return R.escalate(row, correlation_id, "user_request")
    for outcome, check, answer in (("REFUSED_ACTION", guardrails.is_action, R.ACTION_REFUSAL),
                                   ("REFUSED_DATA_ACCESS", guardrails.is_data_access, R.DATA_ACCESS_REFUSAL)):
        if check(norm):
            log_info("guardrail_refused", guardrail="G3", outcome=outcome)
            return R.finish(row, outcome, answer)
    if scope and not guardrails.in_scope(norm):
        log_info("guardrail_refused", guardrail="G3", outcome="REFUSED_SCOPE")
        return R.finish(row, "REFUSED_SCOPE", R.OUT_OF_SCOPE)
    return None


def mask_and_guard(row: dict[str, Any], question: str, correlation_id: str, *, human: bool, scope: bool):
    masked, types = pii.mask(question)            # raw value is discarded from here on
    row["masked_question"], row["pii_types"] = masked, types
    return masked, _guard(row, masked, correlation_id, human=human, scope=scope)


def _parse_rag(res: llm.ChatResult) -> dict | None:
    obj = R.load_json(res.content, res.finish_reason)
    if obj is None:
        return None
    ok = (isinstance(obj.get("answer"), str) and isinstance(obj.get("found"), bool)
          and isinstance(obj.get("source_chunk_ids"), list)
          and all(isinstance(c, str) for c in obj["source_chunk_ids"])
          and R.valid_confidence(obj.get("confidence")))
    if not ok or (obj["found"] and not obj["answer"].strip()):
        return None
    return obj


def run(row: dict[str, Any], raw_body: bytes, correlation_id: str) -> dict[str, Any]:
    # 1. validate (reject, never truncate)
    question = R.check_question(R.parse_body(raw_body).get("question"))
    # 2-5. G1 mask, G2 injection, escalation request, G3 action / data access / scope
    masked, early = mask_and_guard(row, question, correlation_id, human=True, scope=True)
    if early is not None:
        return early
    model = llm.get_llm()
    # 6. embed the masked question
    row["embedding_deployment"] = settings.embedding_deployment
    try:
        vecs, emb_tokens = model.embed([masked])
    except llm.ContentFiltered:
        return R.finish(row, "CONTENT_FILTERED", R.CONTENT_FILTER)
    row["embedding_tokens"] = emb_tokens
    # 7. G4 threshold gate
    try:
        store = vectors.get_store()
        store.ensure_collection()
        hits = store.search(vecs[0], settings.top_k, settings.similarity_threshold)
    except Exception as exc:  # noqa: BLE001
        raise vectors.unavailable() from exc
    row["retrieved_sources"] = [{"document_name": p["document_name"], "page": p["page"], "chunk_id": p["chunk_id"],
                                 "score": round(s, 4)} for p, s in hits]
    row["top_score"] = round(hits[0][1], 4) if hits else None
    if not hits:
        log_info("not_found", reason="below_threshold", top_k=settings.top_k)
        return R.finish(row, "NOT_FOUND", R.NOT_FOUND)
    # 8. render the active template and call chat
    t = prompts.load(settings.rag_template)
    mp = t.model_params
    temperature = settings.temperature if settings.temperature is not None else float(mp.get("temperature", 0.2))
    top_p = settings.top_p if settings.top_p is not None else float(mp.get("top_p", 1.0))
    max_tokens = settings.max_output_tokens or int(mp.get("max_output_tokens", 500))
    row.update(prompt_template=t.id, prompt_version=t.version, model_deployment=settings.chat_deployment,
               temperature=temperature, top_p=top_p)
    context = "\n\n".join(f"[chunk_id: {p['chunk_id']} | document: {p['document_name']} | page: {p['page']}]\n"
                          f"{p['text']}" for p, _ in hits)
    messages = prompts.build_messages(t, {"context": context, "question": masked})
    json_mode = t.response_format == "json_object"

    def call(msgs: list[dict]) -> llm.ChatResult:
        res = model.chat(msgs, temperature=temperature, top_p=top_p, max_tokens=max_tokens, json_mode=json_mode)
        R.add_usage(row, res.usage)
        return res

    try:
        res = call(messages)
        if not json_mode:   # v1 plain baseline: free text, all retrieved chunks, top score as confidence
            answer = R.strip_fences(res.content or "")
            if not answer:
                return R.finish(row, "NOT_FOUND", R.NOT_FOUND)
            sources, confidence = list(row["retrieved_sources"]), hits[0][1]
        else:
            # 9. parse + validate, one repair retry
            parsed = _parse_rag(res)
            if parsed is None:
                repair = messages + ([{"role": "assistant", "content": res.content}] if res.content else [])
                parsed = _parse_rag(call(repair + [{"role": "user", "content": R.REPAIR_MESSAGE}]))
            if parsed is None:
                return R.escalate(row, correlation_id, "invalid_output", error_code="INVALID_MODEL_OUTPUT")
            # 10. G4 output grounding: only retrieved chunk ids count
            found, answer, confidence = parsed["found"], parsed["answer"], float(parsed["confidence"])
            by_id = {p["chunk_id"]: src for (p, _), src in zip(hits, row["retrieved_sources"])}
            cited = {c: by_id[c] for c in parsed["source_chunk_ids"] if c in by_id}
            sources = sorted(cited.values(), key=lambda s: s["score"], reverse=True)
            if not found or not sources:
                log_info("not_found", reason="model_found_false" if not found else "no_valid_citation")
                return R.finish(row, "NOT_FOUND", R.NOT_FOUND)
    except llm.ContentFiltered as cf:
        R.add_usage(row, cf.usage)
        return R.finish(row, "CONTENT_FILTERED", R.CONTENT_FILTER)
    # 11. low confidence -> escalation (answer discarded)
    if round(confidence, 2) < settings.escalation_threshold:
        return R.escalate(row, correlation_id, "low_confidence", confidence=confidence)
    # 12. output PII scan + assemble with disclaimer (13. audit row is written by the caller)
    return R.finish(row, "PASSED", R.scan_output(answer), sources=sources, confidence=confidence)
