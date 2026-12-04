# Progress ledger - bank-genai-capstone

Checkpoint log. Read with `harness/features.json` at the start of every session (CLAUDE.md section 5). Flip a feature to `"passes": true` only after a passing test or a verified manual check.

## Resume here
Live stack verification and experiments (`DEP-01`, `EXP-01..05`). All 8 services, prompts, frontend, Postman collection, docs, and unit/API tests are complete and passing locally. Once `.env` and Docker Desktop are ready, run `docker compose up -d --build`, `.venv/Scripts/python harness/verify_demo_e2e.py`, and `.venv/Scripts/python harness/run_experiments.py`.

## Phase A - harness: DONE
- [x] `harness/features.json` (updated with locally verified `passes: true` for B1-B7, RAG-01..06, LLM-01..06, GOV-01..08, DEP-02, DEP-03; `EXP-01..05` and `DEP-01` remain `false` pending live Docker/Azure run)
- [x] `harness/test_db.py` throwaway PostgreSQL 16 for service tests (port 55433)
- [x] `harness/secret_scan.py` (exit 0 on the current tree)
- [x] `harness/verify_demo_e2e.py` (10 live demo checks against the gateway)
- [x] `harness/run_experiments.py` (E1-E5 through the running stack; `--dry-run`, `--only`; includes GPT-5/6 `reasoning_effort="none"` + `max_completion_tokens` handling in `model_only_call`)
- [x] `prompts/model_only_v1.yaml` (E5 only)

## Phase B - services: DONE (verified locally)
- [x] `auth-service` (B1): 15/15 pytest tests passing
- [x] `customer-service` (B2): 7/7 pytest tests passing
- [x] `account-service` (B2, B7): 13/13 pytest tests passing
- [x] `transaction-service` (B3, B4, B5): 9/9 pytest tests passing
- [x] `notification-service` (B6): 8/8 vitest tests passing
- [x] `document-service` (RAG-01): 10/10 pytest tests passing
- [x] `ai-assistant-service` (RAG-02..06, LLM-01..06, GOV-01..08): 69/69 pytest tests passing (incl. `gpt-6-luna` / GPT-5/6 `reasoning_effort="none"` + `max_completion_tokens` + BadRequest fallback tests) + `prompts/rag_*.yaml`, `prompts/tx_explain_v1.yaml`
- [x] `api-gateway`: 13/13 vitest tests passing (routing, JWT, header stripping, rate limits)
- [x] Harmonized `app/core.py` (JSON logging for uvicorn/pika + 400 `BAD_REQUEST` for non-object body) and `--no-access-log` across all 6 Python services

## Phase C - compose / UI / Postman: DONE (static + build verified)
- [x] `docker-compose.yml` validated with `docker compose --env-file .env.example config -q` (exit 0); live `docker compose up` (`DEP-01`) awaits Docker Desktop + `.env`
- [x] `frontend/` (React + Vite + TS): `tsc --noEmit && vite build` clean
- [x] `postman/bank-genai-capstone.postman_collection.json` complete across folders 0-7

## Phase D - docs / final: IN PROGRESS (live runs pending)
- [x] `README.md` (`DEP-03`), `docs/01-use-cases.md`, `docs/02-llm-fundamentals.md`, `docs/03-architecture.md`, `docs/05-experiments.md` (template), `docs/06-governance.md`
- [x] `harness/secret_scan.py` clean (exit 0, `DEP-02`)
- [ ] Start Docker stack (`DEP-01`) and run `harness/verify_demo_e2e.py`
- [ ] Run `harness/run_experiments.py`, record E1-E5 in `docs/05-experiments.md` and `eval/experiment_summary.json` (`EXP-01..05`)

## Manual steps remaining
1. `cp .env.example .env` and fill in the Azure OpenAI endpoint/key/API version/deployments (e.g. `gpt-6-luna` or `gpt-4o-mini`, plus `text-embedding-3-small`), the Azure Storage connection string, `JWT_SECRET`, `ADMIN_PASSWORD`, all `*_DB_PASSWORD` and `RABBITMQ_DEFAULT_PASS` (never commit `.env`).
2. Start Docker Desktop, then `docker compose up -d --build`.
3. Upload `sample-docs/01..05` (keep `06` for demo step 13), ingest, calibrate `SIMILARITY_THRESHOLD` if needed, run `.venv/Scripts/python harness/run_experiments.py`, and run `.venv/Scripts/python harness/verify_demo_e2e.py`.
4. Set the `COST_PER_1K_*` prices for the deployed models and update `docs/05-experiments.md` + `harness/features.json` (`DEP-01`, `EXP-01..05`) after the live runs pass.

## Blockers / deviations
- In this verification environment, `.env` is absent (no live Azure OpenAI / Azure Blob credentials) and the Docker Desktop daemon is not running (`npipe:////./pipe/dockerDesktopLinuxEngine` unavailable), so `DEP-01`, `verify_demo_e2e.py`, and `EXP-01..05` remain pending until executed against a running Docker + Azure setup.
