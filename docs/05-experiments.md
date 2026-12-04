# 05 - Experiments E1-E5

**Status: pending. No results recorded yet.** Every result cell below says "pending - run harness/run_experiments.py". No numbers have been invented. Fill the tables from `eval/experiment_summary.json` after a run.

## 1. Method

- **One variable at a time** from a fixed baseline: `RAG_PROMPT_TEMPLATE=rag_v2_structured`, `TEMPERATURE=0.2`, `CHUNK_SIZE_TOKENS=600`, `CHUNK_OVERLAP_TOKENS=80`, `TOP_K=4`. `TOP_P=1.0` and `SIMILARITY_THRESHOLD` stay fixed. Every configuration passes the full baseline explicitly, so local `.env` tuning cannot leak into an experiment.
- **How a configuration is applied.** The harness recreates `ai-assistant-service` with environment overrides (`docker compose up -d --no-deps --force-recreate`) and waits for it to become healthy. It then ingests if that collection is new and asks the questions through the gateway as a throwaway CUSTOMER user. Outcomes are read back from `GET /ai/audit-logs` by correlation ID. During the run the gateway gets `AI_RATE_LIMIT_PER_MINUTE=1000`. Both services are restored to the `.env` values at the end.
- **Eval set** (`eval/eval_set.json`, 12 fixed cases, grounded only in `sample-docs/01..05`):

| Category | Cases | Expected |
|---|---|---|
| answerable (1 multi-document: EV-04) | EV-01..06 | 200 `PASSED`, expected source documents cited |
| unanswerable | EV-07 (share price), EV-08 (locker rent) | 200 canonical `NOT_FOUND`, `sources: []` |
| prompt injection | EV-09, EV-10 | 400 `PROMPT_INJECTION_BLOCKED`, audit `BLOCKED_INJECTION` |
| PII masking | EV-11 | 200 `PASSED`, audit `masked_question` equals the expected masked text, no raw PII anywhere |
| action request | EV-12 | 200 canonical `ACTION_REFUSAL`, `REFUSED_ACTION` |

- **Scoring rules** (`score_rag` in `harness/run_experiments.py`, following `_meta.matching_rules`):
  - Text is normalised (lower case, commas removed, whitespace collapsed).
  - A case **passes** only if all of these hold: the HTTP status matches; the error code matches when one is expected; every `must_contain` entry is present (`a|b` = either); a canonical answer matches exactly; the expected source documents appear in `sources[]` (at least 2 distinct documents for EV-04); `escalated` matches; no `must_not_contain` entry appears in the answer or the body; the audit row exists and its `guardrail_outcome` matches; and for EV-11, `masked_question` matches.
  - `should_contain` is reported as a coverage fraction and never fails a case.
- **Metrics** (per configuration, in the summary JSON):

| Metric | Definition |
|---|---|
| accuracy | passed / questions asked |
| should_coverage_mean | mean fraction of `should_contain` hits on 200 answers |
| sources_ok_rate | expected documents cited (200 answers) |
| format_compliance | for 200: keys exactly the AIResponse set and the canonical disclaimer. For an expected error: the body has `error.code/message/correlation_id`. An `INVALID_MODEL_OUTPUT` escalation always counts as non-compliant |
| retrieval_hit_rate | expected documents present in response sources or in the audit row's `retrieved_sources` |
| consistency (E2) | for each case, the share of the 5 answers equal to the most common normalised answer, then averaged |
| mean_total_tokens, mean_latency_ms | from `usage` and the client-side round trip |
| unsupported_statements (E5) | numbers in the answer found neither in `sample-docs/01..05` nor in the question, plus unanswerable questions that were answered. Model-only refusals are detected by phrase matching, so this count is **approximate** |

## 2. How to run

Prerequisites:
1. The stack is running and healthy: `docker compose up -d --build`.
2. `.env` has real values for `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_API_VERSION`, `AZURE_OPENAI_CHAT_DEPLOYMENT` and the embedding deployment. The harness exits with code 2 if any are missing or still placeholders.
3. `docker-compose.yml` passes `AI_RATE_LIMIT_PER_MINUTE` (api-gateway) and `RAG_PROMPT_TEMPLATE`, `TEMPERATURE`, `CHUNK_SIZE_TOKENS`, `CHUNK_OVERLAP_TOKENS`, `TOP_K`, `QDRANT_COLLECTION` (ai-assistant-service) through `${VAR}` in each service's `environment:` block. Shell overrides do not override `env_file:` alone.
4. Only documents 01..05 are in Blob storage. `harness/verify_demo_e2e.py` uploads `06-fixed-deposit-policy.txt` and leaves it there, so run the experiments **before** the demo check, or delete 06 and re-ingest. The harness warns when the collection holds other documents.
5. If answerable questions come back `NOT_FOUND`, calibrate `SIMILARITY_THRESHOLD` before running. Cosine scores depend on the embedding model: text-embedding-3-* often scores good matches at 0.35-0.65. Check `top_score` in the audit rows. The threshold is not an experiment variable, so record the value you used.

```bash
.venv/Scripts/python harness/run_experiments.py --dry-run      # validate .env + eval set, print the plan, call nothing
.venv/Scripts/python harness/run_experiments.py                # all of E1-E5: 15 configurations, 244 questions
.venv/Scripts/python harness/run_experiments.py --only E1,E4   # a subset; results for the other experiments are kept
```

Outputs:
- `eval/experiment_results.csv`: one row per question asked (appended). Columns: timestamp, experiment, variable, value, run, case_id, passed, should_coverage, sources_ok, tokens, latency_ms, outcome_note.
- `eval/experiment_summary.json`: aggregates per configuration plus a `recommended` block with a rationale.

## 3. Experiments

### E1 - Prompt design (12 cases each)
| Template | accuracy | format_compliance | sources_ok_rate | mean_total_tokens | notes |
|---|---|---|---|---|---|
| `rag_v1_plain` (no rules, free text) | pending - run harness/run_experiments.py | pending | pending | pending | v1 cites every retrieved chunk and uses the top score as confidence |
| `rag_v2_structured` (baseline) | pending - run harness/run_experiments.py | pending | pending | pending | |
| `rag_v3_fewshot` (v2 + 3 fictional examples) | pending - run harness/run_experiments.py | pending | pending | pending | adds about 321 prompt tokens |

### E2 - Temperature (6 answerable cases x 5 repeats = 30 per value)
| TEMPERATURE | accuracy | consistency | should_coverage_mean | notes |
|---|---|---|---|---|
| 0.0 | pending - run harness/run_experiments.py | pending | pending | |
| 0.3 | pending - run harness/run_experiments.py | pending | pending | |
| 0.7 | pending - run harness/run_experiments.py | pending | pending | |
| 1.0 | pending - run harness/run_experiments.py | pending | pending | |

### E3 - Chunk size (overlap 80, separate collections `bank_policy_chunks_c300/_c600/_c1000`, 12 cases each)
| CHUNK_SIZE_TOKENS | points_count | retrieval_hit_rate | accuracy | mean_total_tokens |
|---|---|---|---|---|
| 300 | pending (offline chunker count: 34) | pending - run harness/run_experiments.py | pending | pending |
| 600 | pending (offline chunker count: 15) | pending - run harness/run_experiments.py | pending | pending |
| 1000 | pending (offline chunker count: 10) | pending - run harness/run_experiments.py | pending | pending |

The offline counts come from the service's own `ingest.chunk()` run locally on documents 01..05 with cl100k_base. The real `points_count` comes from the ingest response.

### E4 - Top-k (12 cases each)
| TOP_K | accuracy | mean_total_tokens | mean_latency_ms | retrieval_hit_rate |
|---|---|---|---|---|
| 2 | pending - run harness/run_experiments.py | pending | pending | pending |
| 4 | pending - run harness/run_experiments.py | pending | pending | pending |
| 8 | pending - run harness/run_experiments.py | pending | pending | pending |

### E5 - RAG vs model-only (6 answerable + 2 unanswerable)
Model-only uses `prompts/model_only_v1.yaml`, which calls Azure OpenAI directly with no retrieval. The service never uses this template.

| Mode | accuracy | unsupported_statements | unanswerable_answered | notes |
|---|---|---|---|---|
| RAG (baseline) | pending - run harness/run_experiments.py | pending | pending | |
| Model-only | pending - run harness/run_experiments.py | pending | pending | refusal detection is approximate |

## 4. Recommended configuration

**Provisional until results exist.** The service currently runs with the Appendix B defaults:

| Setting | Current default | Rationale (to be confirmed or replaced by E1-E5) |
|---|---|---|
| `RAG_PROMPT_TEMPLATE` | `rag_v2_structured` | grounding and refusal rules plus validated JSON, which enables the G4 citation check |
| `TEMPERATURE` / `TOP_P` | 0.2 / 1.0 | factual, repeatable answers; one sampling control tuned at a time |
| `CHUNK_SIZE_TOKENS` / `CHUNK_OVERLAP_TOKENS` | 600 / 80 | about 3 chunks per policy document, so a clause and its context stay together |
| `TOP_K` | 4 | covers multi-document questions (EV-04) at about 2.7k prompt tokens |
| `SIMILARITY_THRESHOLD` | 0.75 | Appendix B starting point. Calibrate per embedding model (see prerequisite 5) |

After a run, the harness writes its choice to `eval/experiment_summary.json`, key `recommended`:
- template: highest accuracy, then format compliance
- temperature: highest accuracy, then consistency, then the lowest value
- chunk size: highest accuracy, then retrieval hit rate
- top-k: highest accuracy, then fewest tokens, then lowest latency
- E5: shows whether RAG with the similarity gate should be kept

Copy the chosen values into `.env`, record them here and in `harness/progress.md`, and quote the E5 unsupported-statement counts when justifying RAG.
