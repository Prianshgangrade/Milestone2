# Progress ledger - bank-genai-capstone

Checkpoint log. Read with `harness/features.json` at the start of every session (CLAUDE.md section 5). Flip a feature to `"passes": true` only after a passing test or a verified manual check.

## Resume here
Local clean Docker Compose verification (`DEP-01`) + end-to-end demo smoke run (`harness/verify_demo_e2e.py`) on the updated admin-in-the-loop KYC code and Burgundy/Beige interactive frontend.

## Phase A - harness: DONE
- [x] `harness/features.json` (`passes: true` for B1-B7, RAG-01..06, LLM-01..06, GOV-01..08, EXP-01..05, DEP-02, DEP-03; `DEP-01` awaits local Docker Desktop clean rebuild verification)
- [x] `harness/test_db.py` throwaway PostgreSQL 16 for service tests (port 55433)
- [x] `harness/secret_scan.py` (exit 0 clean)
- [x] `harness/verify_demo_e2e.py` (10 live checks updated for `PENDING` -> ADMIN KYC approval -> account creation + `409 KYC_NOT_VERIFIED` + `403 FORBIDDEN_ROLE`)
- [x] `harness/run_experiments.py` (executed E1-E5: 15 configs, 244 queries logged to `eval/experiment_results.csv` and `eval/experiment_summary.json`)
- [x] `prompts/model_only_v1.yaml` (E5 only)

## Phase B - services: DONE (verified locally after latest edits)
- [x] `auth-service` (B1): 15/15 pytest passing
- [x] `customer-service` (B2, Admin KYC): 8/8 pytest passing (`PENDING` default, `GET /customers`, `POST /customers/{id}/kyc`, resubmission when `REJECTED`)
- [x] `account-service` (B2, B7): 14/14 pytest passing (enforces `kyc_status == "VERIFIED"` -> else `409 KYC_NOT_VERIFIED`)
- [x] `transaction-service` (B3, B4, B5): 9/9 pytest passing
- [x] `notification-service` (B6): 8/8 vitest passing
- [x] `document-service` (RAG-01): 10/10 pytest passing
- [x] `ai-assistant-service` (RAG-02..06, LLM-01..06, GOV-01..08): 73/73 pytest passing
- [x] `api-gateway`: 13/13 vitest passing (routes `GET /customers` & `POST /customers/{id}/kyc` as `adminOnly: true`)

## Phase C - compose / UI / Postman: DONE (static + build verified)
- [x] `docker-compose.yml` validated with `docker compose config -q` (exit 0)
- [x] `frontend/` (Burgundy & Warm Beige theme, 3-step KYC onboarding stepper, Admin KYC queue, interactive account quick-actions, balance preview, idempotent replay comparison, searchable statements & expanded audit logs): `tsc --noEmit && vite build` clean
- [x] `postman/bank-genai-capstone.postman_collection.json`: JSON valid, folders `0`-`7` updated with Admin KYC verification and RBAC checks

## Phase D - docs / deliverables (ordered D1-D9 per PDF §6): DONE (except live local DEP-01 rebuild check)
- [x] `docs/DELIVERABLES.md` & `README.md`: deliverables D1-D9 indexed in exact Assessment §6 order; Demo step 10 and Known Limits updated for admin-in-the-loop KYC
- [x] `docs/01-use-cases.md` (§5.1 required evidence), `docs/02-llm-fundamentals.md` (§5.2 required evidence, updated with `TEMPERATURE=0.0` & measured CSV token averages), `docs/03-architecture.md` (D2)
- [x] `docs/postman-collection.md` (D3 companion doc) & `docs/prompt-templates.md` (D5 companion doc)
- [x] `docs/04-rag-evidence.md` (D6): Blob corpus, Qdrant stats (`15` chunks at `600/80`), threshold calibration (`0.40`), `EV-01..08` cited + `NOT_FOUND` evidence
- [x] `docs/05-experiments.md` (D7): full measured tables E1-E5 and final recommended config matching `eval/experiment_summary.json`
- [x] `docs/06-governance.md` (D8): measured unit + E1-E5 guardrail pass results and EV-11 PII-free audit sample format
- [ ] Start local Docker Desktop, run clean rebuild (`docker compose down -v && docker compose up -d --build`) to apply `customer-service/db/init.sql`, verify `DEP-01` (`docker compose ps`), upload `sample-docs/01..05`, run `.venv/Scripts/python harness/verify_demo_e2e.py`, then delete doc 06 and re-ingest before live demo.
