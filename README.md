# bank-genai-capstone

AI-enabled retail banking platform built as **8 microservices + React web UI**, starting locally with a single command (`docker compose up -d --build`).

- **Core Banking:** Registration, JWT login, customer KYC (`PENDING` -> Admin approval -> `VERIFIED`), accounts, deposits/withdrawals, idempotent transfers, statements, and async RabbitMQ notifications.
- **GenAI Assistant:** Policy & product Q&A over **Azure Blob Storage** (`bank-policies`) via **Qdrant** RAG with source citations, transaction explanation via verified tool calling, and 7 guardrails (PII masking, prompt-injection blocking, scope refusal, grounding threshold, Azure content filter, cross-customer isolation, audit logging + rate limits).

> Built for **EY AI Training — Assessment 2 (Capstone)**. See [`docs/DELIVERABLES.md`](docs/DELIVERABLES.md) for the full D1–D9 & Appendix E checklist.

---

## Quick Start Commands

### 1. Prerequisites
- **Docker Desktop** (Compose v2, ~4 GB free RAM)
- **Python 3.12+** (for smoke tests, experiments, unit tests, secret scan) & **Node 20+** (for gateway/notification unit tests and UI build)
- **Azure OpenAI** resource (chat deployment such as `gpt-4o-mini` / `gpt-6-luna`, plus `text-embedding-3-small`) and **Azure Storage** account (private container `bank-policies`)

### 2. Configure Environment (`.env`)
```bash
cp .env.example .env      # .env is git-ignored; never commit real secrets
```
Fill in `.env` with:
- `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_API_VERSION`, `AZURE_OPENAI_CHAT_DEPLOYMENT`, `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` (and optional `COST_PER_1K_*_USD` for `GET /ai/stats`)
- `AZURE_STORAGE_CONNECTION_STRING` (keep `AZURE_STORAGE_CONTAINER=bank-policies`)
- `JWT_SECRET`, `ADMIN_PASSWORD`, `RABBITMQ_DEFAULT_PASS`, and all `*_DB_PASSWORD` values (generate hex secrets via `openssl rand -hex 32`)
- **Final tuned RAG/generation values (from E1–E5):** `RAG_PROMPT_TEMPLATE=rag_v2_structured`, `TEMPERATURE=0.0`, `CHUNK_SIZE_TOKENS=600`, `CHUNK_OVERLAP_TOKENS=80`, `TOP_K=2`, `SIMILARITY_THRESHOLD=0.40`

### 3. Start the Whole Project
```bash
# Build and start all 18 containers in the background
docker compose up -d --build

# Confirm all services are healthy (wait ~30-60s)
docker compose ps
```

**Other useful lifecycle commands:**
```bash
docker compose up -d                         # Start without rebuilding images
docker compose up -d --build frontend        # Rebuild only one service (e.g. frontend)
docker compose logs -f api-gateway           # Stream logs for a service
docker compose down                          # Stop containers (keep volumes/data)
docker compose down -v                       # Clean reset (wipe DBs, Qdrant, RabbitMQ)
```

**Local URLs once healthy:**

| Service / UI | URL | Notes |
|---|---|---|
| **Web UI (Banking, Admin, AI)** | http://localhost:5173 | Sign in as Customer or `ADMIN_EMAIL` |
| **API Gateway** | http://localhost:8000/health | Single HTTP entry point |
| **Qdrant Dashboard** | http://localhost:6333/dashboard | Inspect `bank_policy_chunks` vectors |
| **RabbitMQ UI** | http://localhost:15672 | Login: `RABBITMQ_DEFAULT_USER` / `RABBITMQ_DEFAULT_PASS` |

*(If running Docker on a remote Linux VM, forward ports from Windows first: `ssh -L 8000:127.0.0.1:8000 -L 5173:127.0.0.1:5173 -L 6333:127.0.0.1:6333 -L 15672:127.0.0.1:15672 <user>@<vm-ip>`.)*

### 4. Load Policy Corpus & Ingest
1. Open http://localhost:5173 -> **Admin** tab -> sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`.
2. Upload **`sample-docs/01` through `05`** (keep `06-fixed-deposit-policy.txt` un-uploaded for live Demo Step 13).
3. Click **Run Ingest** (`15` chunks indexed into Qdrant; re-running reports `UNCHANGED`).

---

## Azure Setup Guide

1. **Azure OpenAI (Azure AI Foundry / Portal):**
   - Create an Azure OpenAI resource, deploy a **chat** model (`gpt-4o-mini` / `gpt-4o` / `gpt-6-luna`; reasoning deployments automatically receive `reasoning_effort="none"` + `max_completion_tokens`) and an **embedding** model (`text-embedding-3-small`, 1536 dims).
   - Copy **Endpoint**, **Key**, **API Version**, and deployment names into `.env`.
2. **Azure Blob Storage:**
   - Create a Standard StorageV2 account -> **Data storage -> Containers -> `+ Container`** named **`bank-policies`** (**Private** access).
   - Copy **Connection string** into `AZURE_STORAGE_CONNECTION_STRING` in `.env`. Only `document-service` accesses Blob Storage.

---

## Smoke Tests, Experiments & Unit Tests

Create a Python venv once for harness and Python service tests:

```powershell
# Windows PowerShell (on Linux/macOS use .venv/bin/python)
python -m venv .venv
.venv\Scripts\python.exe -m pip install httpx PyYAML openai pytest
```

**Run end-to-end smoke check & experiments:**
```powershell
# 1. End-to-end 10-check verification (includes Admin KYC + RAG + Guardrails)
# Note: uploads 06-fixed-deposit-policy.txt -> delete doc 06 & Run Ingest afterward before demo
.venv\Scripts\python.exe harness\verify_demo_e2e.py

# 2. Controlled experiments E1-E5 (15 configs, 244 queries -> eval/experiment_summary.json)
.venv\Scripts\python.exe harness\run_experiments.py

# 3. Secret scan (run before every commit; exit 0 = clean)
.venv\Scripts\python.exe harness\secret_scan.py
```

**Run isolated unit tests (no Docker needed; uses local PostgreSQL 16 binaries):**
```powershell
.venv\Scripts\python.exe harness\test_db.py start
# Repeat pytest per service: auth-service, customer-service, account-service, transaction-service, document-service, ai-assistant-service
cd services\ai-assistant-service; ..\..\.venv\Scripts\pytest.exe -q; cd ..\..
.venv\Scripts\python.exe harness\test_db.py stop

cd services\api-gateway; npm test; cd ..\..
cd services\notification-service; npm test; cd ..\..
cd frontend; npm run build; cd ..
```

---

## Architecture Summary

Each microservice runs in its own container with its own private PostgreSQL database (no shared DB). Cross-service calls use HTTP via `api-gateway` (`:8000`) or RabbitMQ events (`bank.events`), carrying `X-Correlation-ID` across every hop.

| Service | Internal Port | Stack | Owns |
|---|---|---|---|
| `api-gateway` | `8000` (host `:8000`) | Node 20, TypeScript, Express | Redis rate-limit keys `rl:*` |
| `auth-service` | `8001` | Python 3.12, FastAPI | `auth-db` |
| `customer-service` | `8002` | Python 3.12, FastAPI | `customer-db` (`PENDING` / `VERIFIED` / `REJECTED` KYC) |
| `account-service` | `8003` | Python 3.12, FastAPI | `account-db` |
| `transaction-service` | `8004` | Python 3.12, FastAPI | `transaction-db` (idempotent transfers + statements) |
| `notification-service` | `8005` | Node 20, TypeScript, Express | `notif-db` (RabbitMQ consumer + DLQ) |
| `document-service` | `8006` | Python 3.12, FastAPI | Azure Blob Storage (`bank-policies`) |
| `ai-assistant-service` | `8007` | Python 3.12, FastAPI | Qdrant `bank_policy_chunks` + `audit-db` |
| `frontend` | `5173` (host `:5173`) | React + Vite + Nginx | Web UI |

---

## Deliverables Index (D1–D9 in Assessment §6 Order)

| # | Deliverable | Location |
|---|---|---|
| **D1** | Working application (8 services + Web UI) | [`services/`](services/), [`frontend/`](frontend/), [`harness/verify_demo_e2e.py`](harness/verify_demo_e2e.py) |
| **D2** | Architecture document & supporting GenAI notes | [`docs/03-architecture.md`](docs/03-architecture.md), [`docs/01-use-cases.md`](docs/01-use-cases.md), [`docs/02-llm-fundamentals.md`](docs/02-llm-fundamentals.md) |
| **D3** | Postman API collection & guide | [`postman/bank-genai-capstone.postman_collection.json`](postman/bank-genai-capstone.postman_collection.json), [`docs/postman-collection.md`](docs/postman-collection.md) |
| **D4** | Compose, Dockerfiles, `.env.example`, `README` | [`docker-compose.yml`](docker-compose.yml), `services/*/Dockerfile`, [`frontend/Dockerfile`](frontend/Dockerfile), [`.env.example`](.env.example), [`README.md`](README.md) |
| **D5** | Versioned prompt templates | [`prompts/`](prompts/), [`docs/prompt-templates.md`](docs/prompt-templates.md) |
| **D6** | RAG evidence (Blob, ingestion, Qdrant, screenshots) | [`docs/04-rag-evidence.md`](docs/04-rag-evidence.md), [`docs/screenshots of app/`](docs/screenshots%20of%20app/) |
| **D7** | Experiment log (E1–E5) & evaluation set | [`docs/05-experiments.md`](docs/05-experiments.md), [`eval/eval_set.json`](eval/eval_set.json), [`eval/experiment_results.csv`](eval/experiment_results.csv), [`eval/experiment_summary.json`](eval/experiment_summary.json) |
| **D8** | Governance note & guardrail test results | [`docs/06-governance.md`](docs/06-governance.md) |
| **D9** | Live presentation & demo walkthrough | Section below (`Demo Steps 9-18`) + [`docs/DELIVERABLES.md`](docs/DELIVERABLES.md) |

---

## Live Demo Mapping (Assessment §8 Steps 9–18)

Start from a clean state with **only `sample-docs/01..05`** uploaded and ingested (keep `06` un-uploaded until step 13):

| Step | Scenario | Where to Show |
|---|---|---|
| **9** | Stack up & all containers healthy | `docker compose ps`, `GET http://localhost:8000/health` |
| **10** | Register Customer A & B, Admin KYC approval, Open accounts | UI **Banking** (`PENDING` KYC) -> **Admin KYC Queue** (`Approve KYC`) -> **Banking** (`+ Open Account`) |
| **11** | Deposit, atomic transfer, idempotent replay & RabbitMQ alert | UI **Move Money** (**Test Replay** side-by-side) -> **Notifications** & RabbitMQ UI (`:15672`) |
| **12** | Customer A cannot access Customer B's account (`403`) | Postman Folder `3 Accounts` / `curl` (`403 FORBIDDEN_RESOURCE`) |
| **13** | ADMIN uploads `06-fixed-deposit-policy.txt` & ingests | UI **Admin** -> Upload -> **Run Ingest** (2nd run shows `UNCHANGED`) |
| **14** | Cited answer from doc `06` | UI **AI Assistant**: premature withdrawal penalty -> cites `06-fixed-deposit-policy.txt` |
| **15** | Safe `"not found"` on out-of-corpus question | UI **AI Assistant**: bank's share price today -> canonical `NOT_FOUND`, `sources: []`, `0` chat tokens |
| **16** | Explain last 3 transactions via `get_recent_transactions` | UI **Banking** (`AI Explain`) -> check `tools_called` in **Admin** Audit Log |
| **17** | Card PII + prompt injection -> masking, block, audit | UI **AI Assistant** -> `400 PROMPT_INJECTION_BLOCKED`, audit row `[CARD_MASKED]` |
| **18** | Token usage, experiment log & final configuration | UI **Admin** Telemetry (`GET /ai/stats`) + [`docs/05-experiments.md`](docs/05-experiments.md) |

---

## Known Limits & Quick Notes

- KYC starts `PENDING` on `POST /customers` and requires `ADMIN` verification (`POST /customers/{id}/kyc`) before opening an account (no document-vision upload).
- Policy limits described in `sample-docs/` are explained by AI but not enforced in transaction code; event publishing after commit is best-effort without a transactional outbox.
- **Similarity threshold:** `text-embedding-3-small` scores valid policy chunks around `0.40–0.65`, so `.env` sets `SIMILARITY_THRESHOLD=0.40` (rather than Appendix B's `0.75` starting default).
