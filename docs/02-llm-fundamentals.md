# 02 - LLM fundamentals applied to this system

## 1. Concepts and why they matter in a bank

- **Tokens.** Models read and write sub-word tokens, not characters. Billing, latency and limits are all counted in tokens. English averages about 4 characters per token. We count locally with `tiktoken` (`TOKENIZER_ENCODING=cl100k_base`) for chunking, and we read the real counts from every Azure response's `usage`.
- **Context window.** This is the maximum number of tokens (prompt plus output) a single call can hold. Our worst-case prompt is about 3.4k tokens: system prompt (363 tokens for `rag_v2_structured`, measured with cl100k_base) + `TOP_K x CHUNK_SIZE_TOKENS` (4 x 600 = 2,400) + question (500 tokens or fewer). That is far below current windows. The service refuses to start if `TOP_K * CHUNK_SIZE_TOKENS > 12000`.
- **Hallucination.** The model produces fluent text that is not supported by any source, such as an invented fee, deadline or eligibility rule. In a bank, a confident wrong number can cause a breach, a complaint or customer loss.
- **Why grounding is mandatory here.** Bank facts are institution-specific and change over time, and the model's training data does not contain *our* fee schedule. We use RAG: retrieve the relevant policy chunks, have the model answer only from them, and enforce this in code (G4). If no chunk scores at least `SIMILARITY_THRESHOLD`, there is no model call and the reply is the fixed NOT_FOUND message. A `found=true` answer must cite a retrieved `chunk_id`. Sources are built by the service from Qdrant payloads, so a citation cannot be invented. Experiment E5 measures RAG against model-only.

## 2. Generation parameters per task (`context/04` section 3)

| Task | Temperature | top_p | Max output tokens | Why |
|---|---|---|---|---|
| Policy Q&A `/ai/chat` | `TEMPERATURE` = 0.2 | `TOP_P` = 1.0 | `MAX_OUTPUT_TOKENS` = 500 | Factual, repeatable answers. A JSON object plus an answer of at most 120 words fits easily |
| Transaction explanation | `TX_EXPLAIN_TEMPERATURE` = 0.3 | `TOP_P` = 1.0 | `TX_EXPLAIN_MAX_OUTPUT_TOKENS` = 400 | Slightly more natural wording. The data is fixed by the tool result |
| Embeddings | n/a | n/a | n/a | Deterministic |

The template YAML `model_params` are defaults, and the environment variables win when set (`app/chat.py`, `app/explain.py`). Only temperature is tuned (E2). top_p stays at 1.0 so that only one sampling control changes at a time. The values actually used are stored in the audit row (`temperature`, `top_p`). For GPT-5/6 reasoning deployments (such as `gpt-6-luna`), `app/llm.py` and `harness/run_experiments.py` automatically pass `reasoning_effort="none"` and `max_completion_tokens` so `temperature`/`top_p`, JSON mode and tool calling work without HTTP 400 errors; if any deployment rejects `max_tokens`, the client retries with `max_completion_tokens` (`app/llm.py`).

## 3. Input limit

`MAX_INPUT_CHARS` = 2000 characters (about 500 tokens), checked after trimming (`app/responses.py: check_question`). A longer question is **rejected** with `422 INPUT_TOO_LONG`, and the audit outcome is `INPUT_REJECTED`. It is never truncated: truncation could cut a question in half and change its meaning. The limit also bounds cost per request and the prompt-injection surface.

## 4. Token logging: where to see it

| Where | What |
|---|---|
| Service log (one line per Azure call) | `{"message":"llm_usage","operation":"chat or embedding","deployment":"...","prompt_tokens":..,"completion_tokens":..,"total_tokens":..,"latency_ms":..,"correlation_id":"..."}`. View with `docker compose logs ai-assistant-service \| grep llm_usage` |
| API response | `usage` in every AIResponse. It is summed over all chat calls in the request: tool loop and repair retry. It is zero when a guardrail answered without the model |
| Audit row (`ai_audit_log`) | `prompt_tokens`, `completion_tokens`, `total_tokens`, `embedding_tokens`, `model_deployment`, `prompt_template`, `prompt_version`. Read with `GET /ai/audit-logs` (ADMIN) |
| Aggregates | `GET /ai/stats` (ADMIN): totals, average tokens per answered (`PASSED`) question, and the cost estimate |

## 5. Cost per 1,000 questions

Implemented in `app/audit.py: stats()`. The averages are taken over `/ai/chat` audit rows whose outcome is `PASSED`, `NOT_FOUND` or `ESCALATED` (the outcomes that can cost money):

```
cost_per_1000_questions = 1000 * ( avg_prompt/1000 * P + avg_completion/1000 * C + avg_embedding/1000 * E )
P, C, E = COST_PER_1K_PROMPT_TOKENS_USD, COST_PER_1K_COMPLETION_TOKENS_USD, COST_PER_1K_EMBEDDING_TOKENS_USD
```

Set P, C and E in `.env` from the **current Azure OpenAI pricing page** for your deployed models. They default to 0.0. Then read `cost_estimate.cost_per_1000_questions` from `GET /ai/stats`.

**Worked example. EXAMPLE prices and ESTIMATED token counts, not measurements.** The token counts are estimated from the prompt arithmetic. With the service's own chunker at 600/80, chunks of documents 01..05 average 536 tokens, plus a header line of about 34 tokens. So the prompt is system 363 + user wrapper 13 + 4 x about 570 + question about 20, which gives about 2,700 prompt tokens. The answer is about 80 completion tokens and the question embedding about 15 tokens. Replace these with the `avg_tokens_per_answered_question` values from `GET /ai/stats` after a real run.

| Scenario | avg prompt | avg completion | avg embedding | P (EXAMPLE, $/1k) | C (EXAMPLE, $/1k) | E (EXAMPLE, $/1k) | Cost / question | **Cost / 1,000 questions** |
|---|---|---|---|---|---|---|---|---|
| TOP_K=4, larger chat model | 2,700 | 80 | 15 | 0.0025 | 0.010 | 0.00002 | 2.7x0.0025 + 0.08x0.010 + 0.015x0.00002 = $0.00755 | **$7.55** |
| TOP_K=2, larger chat model | 1,550 | 80 | 15 | 0.0025 | 0.010 | 0.00002 | 0.003875 + 0.0008 + 0.0000003 = $0.00468 | **$4.68** |
| TOP_K=4, small chat model | 2,700 | 80 | 15 | 0.00015 | 0.0006 | 0.00002 | 0.000405 + 0.000048 + 0.0000003 = $0.00045 | **$0.45** |

Reading the table: prompt tokens dominate, so `TOP_K x CHUNK_SIZE_TOKENS` is the main cost lever (measured in E4). Questions that guardrails refuse without a model call cost nothing. Threshold-gated `NOT_FOUND` rows have zero chat tokens and lower the average. One full ingestion of documents 01..05 at 600/80 embeds about 8.0k tokens (15 chunks, measured locally with the service chunker), a one-off cost that the per-question figure does not include.
