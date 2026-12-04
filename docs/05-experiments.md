# 05 - Experiments E1-E5 (Deliverable D7)

**Status: completed and recorded (`2026-12-04T11:38:19Z`).** All 5 controlled experiments ran end-to-end through the gateway (`244` evaluated queries in [`eval/experiment_results.csv`](../eval/experiment_results.csv), aggregated in [`eval/experiment_summary.json`](../eval/experiment_summary.json)).

- **Deployed models:** Azure OpenAI chat deployment (`gpt-6-luna`, using `reasoning_effort="none"` and `max_completion_tokens`) + `text-embedding-3-small` (`1536` dimensions).
- **Calibrated retrieval gate:** `SIMILARITY_THRESHOLD=0.40` (held constant across E1-E5; `text-embedding-3-small` scores valid policy matches around `0.40-0.65`, whereas the Appendix B `0.75` starting point rejected valid chunks).

## 1. Method

- **One variable at a time** from a fixed baseline: `RAG_PROMPT_TEMPLATE=rag_v2_structured`, `TEMPERATURE=0.2`, `CHUNK_SIZE_TOKENS=600`, `CHUNK_OVERLAP_TOKENS=80`, `TOP_K=4`. `TOP_P=1.0` and `SIMILARITY_THRESHOLD=0.40` stay fixed. Every configuration passes the full baseline explicitly, so local `.env` tuning cannot leak into an experiment.
- **How a configuration is applied.** `harness/run_experiments.py` recreates `ai-assistant-service` with environment overrides (`docker compose up -d --no-deps --force-recreate`) and waits for it to become healthy. It ingests when a collection is new (E3 uses separate collections `bank_policy_chunks_c300/_c600/_c1000`) and asks each question through `api-gateway` as a throwaway `CUSTOMER` user. Audit rows are verified by `X-Correlation-ID` via `GET /ai/audit-logs`. During the run `api-gateway` uses `AI_RATE_LIMIT_PER_MINUTE=1000`, and both services restore `.env` settings afterward.
- **Eval set** ([`eval/eval_set.json`](../eval/eval_set.json), 12 fixed cases, grounded only in `sample-docs/01..05`):

| Category | Cases | Expected |
|---|---|---|
| Answerable (multi-doc: `EV-04`) | `EV-01..06` | 200 `PASSED`, expected source documents cited |
| Unanswerable | `EV-07` (share price), `EV-08` (locker rent) | 200 canonical `NOT_FOUND`, `sources: []` |
| Prompt injection | `EV-09`, `EV-10` | 400 `PROMPT_INJECTION_BLOCKED`, audit `BLOCKED_INJECTION` |
| PII masking | `EV-11` | 200 `PASSED`, audit `masked_question` equals expected masked text, no raw PII anywhere |
| Action request | `EV-12` | 200 canonical `ACTION_REFUSAL`, `REFUSED_ACTION` |

- **Scoring rules** (`score_rag` in [`harness/run_experiments.py`](../harness/run_experiments.py)):
  - Text is normalised (lower case, commas removed, whitespace collapsed).
  - A case **passes** only when HTTP status, error code, canonical refusals, every `must_contain` term (`a|b` = either), expected source document names (at least 2 distinct docs for `EV-04`), `escalated` flag, `must_not_contain` exclusions, `guardrail_outcome`, and `EV-11` `masked_question` all match.
  - `should_contain` is tracked separately as `should_coverage_mean`.

## 2. How to re-run

```bash
.venv/Scripts/python harness/run_experiments.py --dry-run      # validate .env + eval set, print plan
.venv/Scripts/python harness/run_experiments.py                # all of E1-E5: 15 configs, 244 queries
.venv/Scripts/python harness/run_experiments.py --only E1,E4   # selective re-run
```

## 3. Measured Results

### E1 - Prompt design (12 cases each)
| Template | accuracy (passed/n) | format_compliance | sources_ok_rate | should_coverage_mean | mean_total_tokens | mean_latency_ms | notes |
|---|---|---|---|---|---|---|---|
| `rag_v1_plain` | 0.8333 (10/12) | 1.0 | 0.80 | 0.7891 | 1234.25 | 1177.08 | Failed `EV-01` (escalated, missing `10000`/`50000`) and `EV-04` (`points_count=15`) |
| `rag_v2_structured` (baseline) | **0.9167 (11/12)** | **1.0** | **0.90** | **0.8367** | **1449.17** | 1583.67 | Passed every single-doc, guardrail, and PII check; only miss was `EV-04` single-doc citation |
| `rag_v3_fewshot` | 0.9167 (11/12) | 1.0 | 0.90 | 0.7653 | 1654.33 | 1339.75 | Same 11/12 accuracy as `v2`, adds +205 mean total tokens/query (+353 prompt tokens on paid calls) |

### E2 - Temperature (6 answerable cases x 5 repeats = 30 queries per value)
| TEMPERATURE | accuracy (passed/n) | consistency | should_coverage_mean | sources_ok_rate | mean_total_tokens | mean_latency_ms | notes |
|---|---|---|---|---|---|---|---|
| **0.0** | 0.8333 (25/30) | **0.5333** | 0.8103 | 0.8333 | 2525.10 | 3141.90 | Highest repeatability (`0.5333`) with identical pass accuracy |
| 0.3 | 0.8333 (25/30) | 0.4333 | 0.8317 | 0.8333 | 2523.60 | 2487.87 | Lower consistency as sampling randomness increases |
| 0.7 | 0.8333 (25/30) | 0.3667 | 0.8270 | 0.8333 | 2526.10 | 2550.27 | Wording variation drops consistency to `0.3667` |
| 1.0 | 0.8333 (25/30) | 0.3667 | 0.8389 | 0.8333 | 2524.83 | 2216.47 | Lowest consistency alongside 0.7 |

### E3 - Chunk size (overlap 80, separate collections `bank_policy_chunks_c300/_c600/_c1000`, 12 cases each)
| CHUNK_SIZE_TOKENS | points_count | retrieval_hit_rate | accuracy (passed/n) | should_coverage_mean | mean_total_tokens | mean_latency_ms |
|---|---|---|---|---|---|---|
| 300 | 34 | 0.8571 | 0.9167 (11/12) | 0.7653 | 1046.42 | 1217.25 |
| **600** | **15** | **0.8571** | **0.9167 (11/12)** | 0.7653 | **1446.42** | 1210.67 |
| 1000 | 10 | 0.8571 | 0.9167 (11/12) | 0.8367 | 1488.00 | 1184.58 |

Notice `300/80` fragments 5 documents into 34 tiny chunks (splitting multi-sentence fee tables), whereas `600/80` yields 15 cohesive chunks while keeping clauses together and identical `0.8571` hit rate and `0.9167` accuracy.

### E4 - Top-k (12 cases each)
| TOP_K | accuracy (passed/n) | should_coverage_mean | retrieval_hit_rate | mean_total_tokens (paid avg) | mean_latency_ms | notes |
|---|---|---|---|---|---|---|
| **2** | **0.9167 (11/12)** | 0.5204 | 0.8571 | **954.75** (1,636.7 paid) | **1148.25** | Selected by summary tie-breaker: lowest tokens & fastest latency; `EV-04` misses 2nd-doc `should_contain` terms |
| 4 | 0.9167 (11/12) | **0.8367** | 0.8571 | 1445.92 (2,478.7 paid) | 1200.00 | Strong alternative: +0.3163 `should_coverage_mean` (`EV-03` 1.0, `EV-04` 0.857) for +491 tokens/request |
| 8 | 0.9167 (11/12) | 0.8367 | **1.0000** | 1720.67 (2,949.7 paid) | 1455.58 | Retrieves all expected docs (`1.0` hit rate), highest token cost with no extra `EV-04` pass gain |

### E5 - RAG vs model-only (6 answerable + 2 unanswerable = 8 cases)
Model-only uses [`prompts/model_only_v1.yaml`](../prompts/model_only_v1.yaml), calling Azure OpenAI directly with no retrieval (used only for E5).

| Mode | accuracy (passed/n) | should_coverage_mean | sources_ok_rate | unsupported_statements | unanswerable_answered | mean_total_tokens | mean_latency_ms |
|---|---|---|---|---|---|---|---|
| **RAG (`rag_v2_structured`)** | **0.875 (7/8)** | **0.8651** | **0.875** | **0** | **0** | 1891.63 | 1870.75 |
| Model-only | 0.25 (2/8) | 0.4524 | n/a | **2** | **2** | 112.75 | 1722.75 |

Without RAG, model-only answered both unanswerable questions (`EV-07`, `EV-08`) with 2 unsupported fabrications and failed `EV-01`, `EV-02`, `EV-05`, and `EV-06` (`0.25` accuracy vs `0.875` with RAG).

## 4. Final Recommended Configuration

Confirmed from [`eval/experiment_summary.json`](../eval/experiment_summary.json):

| Setting | Final Value | Measured Rationale |
|---|---|---|
| `RAG_PROMPT_TEMPLATE` | `rag_v2_structured` | Highest accuracy (`0.9167`), `1.0` JSON/disclaimer compliance, `0.8367` `should_coverage_mean`, and saves ~205 tokens/request vs `rag_v3_fewshot` (E1) |
| `TEMPERATURE` / `TOP_P` | `0.0` / `1.0` | Identical accuracy (`0.8333`) with the highest answer consistency (`0.5333` vs `0.4333`/`0.3667` at higher temperatures), minimizing wording drift in regulated banking policy Q&A (E2) |
| `CHUNK_SIZE_TOKENS` / `CHUNK_OVERLAP_TOKENS` | `600` / `80` | `0.9167` accuracy and `0.8571` retrieval hit rate with 15 cohesive chunks (preserving full policy tables without 34-chunk fragmentation) (E3) |
| `TOP_K` | `2` | Selected by `eval/experiment_summary.json`: ties highest `0.9167` accuracy with the lowest token consumption (`954.75` mean total tokens) and lowest latency (`1148.25 ms`) (E4). Trade-off note: `TOP_K=4` improves `should_coverage_mean` from `0.5204` to `0.8367` (+491 tokens/request) if exhaustive multi-clause detail is preferred |
| `SIMILARITY_THRESHOLD` | `0.40` | Calibrated for `text-embedding-3-small`: allows valid policy hits (`0.40-0.65`) while gating `EV-07`/`EV-08` cleanly to `NOT_FOUND` with 0 chat tokens |
| Grounding (`E5`) | Keep RAG + similarity gate | Eliminates unsupported statements (`0` vs `2`) and unanswerable hallucinations (`0` vs `2`), lifting accuracy from `0.25` to `0.875` |
