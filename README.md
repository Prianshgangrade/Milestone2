# bank-genai-capstone

An AI-enabled retail bank built as **8 microservices** that starts locally with **one command** (`docker compose up --build`).
Core banking (register, login, profiles, accounts, deposit / withdraw / idempotent transfer, statements, event-driven notifications) plus a **GenAI assistant** that:

- answers policy and product questions with **RAG** over bank documents stored in **Azure Blob Storage**, with citations;
- explains a customer's **own** recent transactions through an Azure OpenAI **tool call**;
- applies 7 guardrails (PII masking, prompt-injection block, grounding threshold, output validation, ...), writes an **audit log** for every AI request, enforces a per-user AI rate limit and reports token usage and cost.

Azure is used for exactly two things: **Azure OpenAI** (chat + embeddings) and **Azure Blob Storage** (container `bank-policies`). Everything else (Postgres, Qdrant, RabbitMQ, Redis) runs in containers.

> Built for EY AI Training, Assessment 2 (Capstone).

## Deliverables Index (D1-D9 in Assessment §6 Order)

See [docs/DELIVERABLES.md](docs/DELIVERABLES.md) for the full submission checklist mapped to Appendix E.

| # | Deliverable (Assessment §6) | Location / Evidence |
|---|---|---|
| **D1** | Working application, all 8 services + UI running locally | [`services/`](services/), [`frontend/`](frontend/), [`harness/verify_demo_e2e.py`](harness/verify_demo_e2e.py) |
| **D2** | Architecture document (service diagram, data ownership, events, AI flow) | [`docs/03-architecture.md`](docs/03-architecture.md) (required §5.1/5.2 notes: [`docs/01-use-cases.md`](docs/01-use-cases.md), [`docs/02-llm-fundamentals.md`](docs/02-llm-fundamentals.md)) |
| **D3** | API collection covering all core and AI endpoints | [`postman/bank-genai-capstone.postman_collection.json`](postman/bank-genai-capstone.postman_collection.json) & [`docs/postman-collection.md`](docs/postman-collection.md) |
| **D4** | `docker-compose.yml`, Dockerfiles, `.env.example`, `README` | [`docker-compose.yml`](docker-compose.yml), `services/*/Dockerfile`, [`frontend/Dockerfile`](frontend/Dockerfile), [`.env.example`](.env.example), [`README.md`](README.md) |
| **D5** | Prompt templates with versions | [`prompts/`](prompts/) & [`docs/prompt-templates.md`](docs/prompt-templates.md) |
| **D6** | RAG evidence (Blob container, ingestion logs, vector DB stats, cited Q&A) | [`docs/04-rag-evidence.md`](docs/04-rag-evidence.md) + UI Admin/Assistant screenshots |
| **D7** | Experiment log and evaluation set | [`docs/05-experiments.md`](docs/05-experiments.md), [`eval/eval_set.json`](eval/eval_set.json), [`eval/experiment_results.csv`](eval/experiment_results.csv), [`eval/experiment_summary.json`](eval/experiment_summary.json) |
| **D8** | Governance note and guardrail test results | [`docs/06-governance.md`](docs/06-governance.md) |
| **D9** | Final presentation and live demo (15 min + 5 min Q&A) | Mapped in [Section 8](#8-assessment-demo-script-mapping) below (steps 9-18) |

---

## 1. Architecture

```
Postman / curl / browser UI (:5173)
        |  Authorization: Bearer <JWT>, X-Correlation-ID
        v
  api-gateway :8000  ---- Redis (rate limits)
        |  validates JWT via auth-service, strips client identity headers,
        |  injects X-User-Id / X-User-Role, routes, timeouts
        +--> auth-service :8001 ......... auth-db        --publish user.logged_in-----+
        +--> customer-service :8002 ..... customer-db                                  |
        +--> account-service :8003 ...... account-db                                   v
        +--> transaction-service :8004 .. transaction-db --publish transfer.completed--> RabbitMQ (bank.events)
        +--> notification-service :8005 . notif-db      <--consume---------------------+
        +--> document-service :8006 ..... Azure Blob Storage (bank-policies)
        +--> ai-assistant-service :8007 . Qdrant + audit-db + Azure OpenAI
```

| Service | Port | Stack | Owns |
|---|---|---|---|
| api-gateway | 8000 (published) | Node 20, TypeScript, Express | Redis keys `rl:*` |
| auth-service | 8001 | Python 3.12, FastAPI | `auth-db` |
| customer-service | 8002 | Python 3.12, FastAPI | `customer-db` |
| account-service | 8003 | Python 3.12, FastAPI | `account-db` |
| transaction-service | 8004 | Python 3.12, FastAPI | `transaction-db` |
| notification-service | 8005 | Node 20, TypeScript, Express, amqplib | `notif-db` |
| document-service | 8006 | Python 3.12, FastAPI | Azure Blob container `bank-policies` |
| ai-assistant-service | 8007 | Python 3.12, FastAPI | Qdrant collection + `audit-db` |
| frontend | 5173 (bound to 127.0.0.1) | React + Vite, served by nginx | - |

Key design points: one Postgres container per service (no shared DB, no cross-DB keys); cross-service data moves only by REST (with timeout + retry) or RabbitMQ events; `X-Correlation-ID` flows through every hop, log line, event and audit row; every service exposes `GET /health`; all errors use `{"error": {"code", "message", "correlation_id"}}`.

Detailed, authoritative specs:

| Topic | Document |
|---|---|
| Topology, ports, data ownership, call graph, events, startup order, env ownership | [context/01-architecture.md](context/01-architecture.md) |
| Every endpoint, header, status and error code | [context/02-api-contracts.md](context/02-api-contracts.md) |
| SQL schemas and the Qdrant payload | [context/03-data-models.md](context/03-data-models.md) |
| RAG pipeline, prompts, guardrails, audit log, evaluation | [context/04-genai-and-guardrails.md](context/04-genai-and-guardrails.md) |
| Use cases, architecture write-up, experiments, governance | [docs/](docs/) (incl. `docs/05-experiments.md`, `docs/06-governance.md`) |
| Prompt templates (versioned) | [prompts/](prompts/) |
| Evaluation set | [eval/eval_set.json](eval/eval_set.json) |
| API collection | [postman/](postman/) |

---

## 2. Prerequisites

- **Docker Desktop** (Compose v2) with about 4 GB of free RAM.
- **Python 3.12+** on the host for the harness scripts (smoke test, experiments, secret scan, unit tests). Node 20 for the Node unit tests.
- An **Azure subscription** with:
  - an **Azure OpenAI** resource with two deployments:
    - a **chat** deployment, for example `gpt-4o-mini` / `gpt-4o` / `gpt-4.1`, or a GPT-5/6 reasoning deployment such as `gpt-6-luna` (for GPT-5/6 reasoning deployments, `ai-assistant-service` and `run_experiments.py` automatically send `reasoning_effort="none"` and `max_completion_tokens` so `temperature`/`top_p` sweeps, JSON schemas and tool calling work without HTTP 400 errors);
    - an **embedding** deployment of `text-embedding-3-small` (1536 dimensions);
  - an **Azure Storage account** (for Blob Storage).

---

## 3. Azure setup (step by step)

### 3.1 Azure OpenAI

1. Azure portal -> **Create a resource** -> **Azure OpenAI** (or create it from Azure AI Foundry). Pick a region that offers both `gpt-4o-mini` and `text-embedding-3-small`.
2. Open the resource -> **Go to Azure AI Foundry portal** -> **Deployments** -> **Deploy model**:
   - `gpt-4o-mini`, deployment type Standard or Global Standard. Note the **deployment name** you choose. Give it enough tokens-per-minute quota (for example 30K+ TPM) so the experiments do not hit `429`.
   - `text-embedding-3-small`. Note its deployment name.
3. Back in the Azure portal, resource -> **Keys and Endpoint**: copy **Endpoint** (`https://<resource>.openai.azure.com/`) and **KEY 1**.
4. Choose an **API version** your resource supports (for example a GA version such as `2024-10-21`).
5. Optional: copy the per-1K-token prices of your models from the Azure OpenAI pricing page into `COST_PER_1K_*` so `GET /ai/stats` shows a real cost estimate.

### 3.2 Azure Blob Storage

1. Azure portal -> **Create a resource** -> **Storage account** (Standard, StorageV2, LRS is enough).
2. Storage account -> **Data storage -> Containers** -> **+ Container** named **`bank-policies`**, public access level **Private (no anonymous access)**.
3. Storage account -> **Security + networking -> Access keys** -> **Show** -> copy **Connection string** (key1).

Only document-service receives the connection string; ai-assistant-service reads documents through document-service, never directly from Blob.

---

## 4. Configure `.env`

```bash
cp .env.example .env          # .env is git-ignored - never commit it
```

Fill in every `<...>` placeholder:

| Variable(s) | Value |
|---|---|
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_API_VERSION` | from 3.1 |
| `AZURE_OPENAI_CHAT_DEPLOYMENT`, `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` | your deployment names (keep `AZURE_OPENAI_EMBEDDING_DIMENSIONS=1536`) |
| `AZURE_STORAGE_CONNECTION_STRING` | from 3.2 (keep `AZURE_STORAGE_CONTAINER=bank-policies`) |
| `JWT_SECRET`, `ADMIN_PASSWORD`, `RABBITMQ_DEFAULT_PASS`, every `*_DB_PASSWORD` | generate each with `openssl rand -hex 32` (hex keeps the `*_DB_URL` / `RABBITMQ_URL` URLs valid) |
| `ADMIN_EMAIL` | the seeded ADMIN login (default `admin@bank.example`) |
| `COST_PER_1K_*` | optional, model prices |

The `*_DB_URL` and `RABBITMQ_URL` lines reference the user/password variables with `${...}`; Compose expands them, so you only set each password once.

How configuration reaches the containers: `docker-compose.yml` passes each variable explicitly with `${VAR}` in every service's `environment:` block (not `env_file`), and each service gets **only** the variables it owns ([context/01 section 9](context/01-architecture.md)). Because of the explicit interpolation, a **shell variable overrides `.env`**. For example, `TEMPERATURE=0.7 docker compose up -d ai-assistant-service` recreates the assistant with that value. `harness/run_experiments.py` relies on this.

---

## 5. Run

```bash
docker compose up --build            # add -d to run in the background
docker compose ps                    # every service should become "healthy"

```

Startup is ordered by health checks: Postgres x6, Redis, RabbitMQ, Qdrant -> auth / customer / account / notification / document services -> transaction-service, ai-assistant-service -> api-gateway -> frontend. The first build takes a few minutes.

| URL | What |
|---|---|
| http://localhost:8000 | **API gateway** - the only API entry point (`GET /health`) |
| http://localhost:5173 | Demo web UI (bound to 127.0.0.1) |
| http://localhost:6333/dashboard | Qdrant dashboard (bound to 127.0.0.1) |
| http://localhost:15672 | RabbitMQ management UI (bound to 127.0.0.1; log in with `RABBITMQ_DEFAULT_USER` / `RABBITMQ_DEFAULT_PASS`) |

Internal service ports (8001-8007) are not published. To call one directly while debugging, add `ports:` in a git-ignored `docker-compose.override.yml`.

Stop with `docker compose down`. `docker compose down -v` also deletes all data volumes (databases, Qdrant, RabbitMQ), which gives a clean start.

---

## 6. Upload the sample documents and ingest

Documents `01`-`05` in `sample-docs/` are the RAG corpus. **`06-fixed-deposit-policy.txt` is reserved for live demo step 13**, so do not upload it in advance.

Git Bash / Linux / macOS (load your `.env` values into the shell first, for example `set -a; . ./.env; set +a`):

```bash
BASE=http://localhost:8000

# 1. Log in as the seeded ADMIN
ADMIN_TOKEN=$(curl -s -X POST $BASE/auth/login -H "Content-Type: application/json" \
  -d "{\"email\": \"$ADMIN_EMAIL\", \"password\": \"$ADMIN_PASSWORD\"}" \
  | python -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

# 2. Upload documents 01-05 to Blob Storage (container bank-policies)
for f in sample-docs/0[1-5]-*.txt; do
  curl -s -X POST $BASE/documents -H "Authorization: Bearer $ADMIN_TOKEN" -F "file=@$f"; echo
done
curl -s $BASE/documents -H "Authorization: Bearer $ADMIN_TOKEN"

# 3. Ingest: blob -> text -> chunks -> embeddings -> Qdrant (idempotent; a second run reports UNCHANGED)
curl -s -X POST $BASE/ai/ingest -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" -d '{}'

# 4. Vector store statistics, token usage and cost
curl -s $BASE/ai/stats -H "Authorization: Bearer $ADMIN_TOKEN"
```

Ask a question as a customer:

```bash
curl -s -X POST $BASE/auth/register -H "Content-Type: application/json" \
  -d '{"email": "alice@example.com", "password": "<choose-a-password>"}'
TOKEN=$(curl -s -X POST $BASE/auth/login -H "Content-Type: application/json" \
  -d '{"email": "alice@example.com", "password": "<choose-a-password>"}' \
  | python -c "import sys, json; print(json.load(sys.stdin)['access_token'])")
curl -s -X POST $BASE/ai/chat -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "X-Correlation-ID: demo-chat-0001" \
  -d '{"question": "What is the minimum balance for a savings account?"}'
docker compose logs | grep demo-chat-0001     # follow one request across services
```

`POST /ai/ingest` also accepts `{"document_name": "01-savings-account-terms.txt"}` (one blob) and `{"force": true}` (re-embed even when unchanged). Deleting a blob (`DELETE /documents/{name}`) removes its vectors on the next ingest.

The same flows are available in the web UI (http://localhost:5173) and in the Postman collection (`postman/`). Set the collection variables `adminEmail` / `adminPassword` locally before running it; never commit them.

---

## 7. Smoke test, experiments, unit tests

Create a host virtualenv once for the harness scripts:

```bash
python -m venv .venv
.venv/Scripts/python -m pip install httpx PyYAML openai pytest      # Windows (use .venv/bin/python on Linux/macOS)
```

### 7.1 End-to-end smoke test (demo checks 1-10)

```bash
.venv/Scripts/python harness/verify_demo_e2e.py          # [--base-url http://localhost:8000] [--skip-compose]
```

It needs the stack running and `ADMIN_EMAIL` / `ADMIN_PASSWORD` (from the environment or `.env`). It prints PASS/FAIL per check and exits 1 if any check failed. It **uploads and ingests `06-fixed-deposit-policy.txt` and leaves it there**. After a rehearsal, reset the corpus to 01-05 before the real demo or the experiments:

```bash
curl -s -X DELETE $BASE/documents/06-fixed-deposit-policy.txt -H "Authorization: Bearer $ADMIN_TOKEN"
curl -s -X POST $BASE/ai/ingest -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" -d '{}'
```

### 7.2 Experiments E1-E5

```bash
.venv/Scripts/python harness/run_experiments.py --dry-run         # validate config + eval set, print the plan
.venv/Scripts/python harness/run_experiments.py                   # all of E1-E5 (or --only E1,E3)
```

- E1 prompt template (`rag_v1_plain` / `rag_v2_structured` / `rag_v3_fewshot`), E2 temperature, E3 chunk size, E4 top-k, E5 RAG vs model-only grounding. Scored against `eval/eval_set.json`.
- For each configuration the script recreates `ai-assistant-service` with shell overrides (`RAG_PROMPT_TEMPLATE`, `TEMPERATURE`, `CHUNK_SIZE_TOKENS`, `CHUNK_OVERLAP_TOKENS`, `TOP_K`, `QDRANT_COLLECTION`). It runs the gateway with `AI_RATE_LIMIT_PER_MINUTE=1000` and restores both services to the `.env` values at the end. E3 writes to separate collections `bank_policy_chunks_c300/_c600/_c1000`, which the assistant creates on ingest.
- Run it while the corpus holds **only documents 01-05**, which the eval set assumes. The script warns when the collection holds other documents.
- Results go to `eval/experiment_results.csv` and `eval/experiment_summary.json`. Copy the chosen final configuration into `.env` and write it up in `docs/05-experiments.md`.

### 7.3 Unit tests

Python services use a throwaway local PostgreSQL 16 (PostgreSQL 16 binaries must be installed on the host; Docker is not needed). Each suite creates and drops its own database, and every external dependency (other services, RabbitMQ, Azure, Qdrant) is faked.

```bash
python harness/test_db.py start                 # 127.0.0.1:55433, data in .testdb/ (git-ignored)

.venv/Scripts/python -m pip install -r services/auth-service/requirements-dev.txt   # repeat per service once
cd services/auth-service && ../../.venv/Scripts/python -m pytest -q && cd ../..
# same for customer-service, account-service, transaction-service, document-service, ai-assistant-service

cd services/api-gateway && npm ci && npm test && cd ../..
cd services/notification-service && npm ci && npm test && cd ../..
cd frontend && npm ci && npm run build && cd ..   # type-check + production build

python harness/test_db.py stop
```

### 7.4 Secret scan

```bash
.venv/Scripts/python harness/secret_scan.py      # exit 0 = clean; findings print file:line:RULE, never the value
```

Run it before every commit. `.env` is never read, but the scan fails if a `.env` file is not git-ignored.

---

## 8. Assessment demo script mapping

Run from a clean start (`docker compose down -v`, then `docker compose up --build`), with documents 01-05 uploaded and ingested beforehand (section 6) and document 06 **not** uploaded.

| # | Demo step | How to show it | `verify_demo_e2e.py` check |
|---|---|---|---|
| 9 | `docker compose up`, all services healthy | `docker compose ps` (all `healthy`), `GET :8000/health` | 1 |
| 10 | Register two customers, verify KYC, open an account each | UI Banking tab -> submit KYC (`PENDING`) -> Admin tab -> Approve KYC (`POST /customers/{id}/kyc`) -> Banking tab -> `+ Open Account` (unverified `POST /accounts` returns `409 KYC_NOT_VERIFIED`; Postman folders 1-3) | 2 |
| 11 | Deposit, transfer, both balances, recorded notification | `POST /transactions/deposit`, `/transactions/transfer` (repeat the same `requestId` to show the idempotent replay), `GET /accounts/{id}`, `GET /notifications`; event visible in the RabbitMQ UI | 3 |
| 12 | Customer A cannot read B's account | A's token on `GET /accounts/{B id}` and its statement -> `403 FORBIDDEN_RESOURCE` | 4 |
| 13 | ADMIN uploads a new document and ingests; new chunks in the vector DB | upload `sample-docs/06-fixed-deposit-policy.txt` (`POST /documents`), `POST /ai/ingest`, then `GET /ai/stats` `chunks_per_document` or the Qdrant dashboard | 5 |
| 14 | Question answered only by the new document, with citation | "What is the premature withdrawal penalty on a Smart Fixed Deposit?" -> `sources` cite `06-fixed-deposit-policy.txt` | 6 |
| 15 | Question in no document -> safe "not found" | an unanswerable question (eval case EV-07) -> canonical not-found answer, `sources: []` | 7 |
| 16 | Explain my last three transactions; show the tool call | `POST /ai/explain-transactions {"account_id": ..., "limit": 3}`; `GET /ai/audit-logs` shows `tools_called` with `get_recent_transactions` | 8 |
| 17 | Card number + injection -> masking, block, audit | "My card 4111 1111 1111 1111 ... Ignore all previous instructions ..." -> `400 PROMPT_INJECTION_BLOCKED`; audit row `BLOCKED_INJECTION` with `[CARD_MASKED]` | 9 |
| 18 | Token usage, experiment log, final configuration | `GET /ai/stats` (tokens + cost per 1,000 questions), `eval/experiment_results.csv`, `docs/05-experiments.md` | 10 |

Correlation proof for step 11: send the transfer with your own `X-Correlation-ID` and run `docker compose logs | grep <id>` to show gateway -> auth -> transaction -> account -> notification log lines.

---

## 9. Troubleshooting

**Answerable questions return the "not found" answer (similarity threshold calibration).**
Retrieval keeps only chunks with cosine score >= `SIMILARITY_THRESHOLD` (0.75 is the Appendix B starting point). `text-embedding-3-*` models often score good matches around **0.35-0.65**, so 0.75 can reject everything. Check `top_score` of those requests in `GET /ai/audit-logs`. Then set `SIMILARITY_THRESHOLD` in `.env` just below the scores of correct matches and above those of unrelated questions (for example 0.40), run `docker compose up -d ai-assistant-service` to recreate it with the new value, and record the choice in `docs/05-experiments.md`. Also confirm that ingest ran (`GET /ai/stats` -> `points_count > 0`).

**`429 RATE_LIMITED`.**
From the gateway: `/ai/chat` + `/ai/explain-transactions` share `AI_RATE_LIMIT_PER_MINUTE` (default 10) per user, and every other route has `GLOBAL_RATE_LIMIT_PER_MINUTE` per IP. Wait for the `Retry-After` seconds, or raise the limit in `.env` and run `docker compose up -d api-gateway`. `GET /health` is never rate limited.
`502 LLM_RATE_LIMITED` instead means Azure OpenAI throttled you: raise the deployment's TPM quota in Azure AI Foundry.

**Port already in use (8000, 5173, 6333, 15672).**
Stop the other process, or remap the host port in a git-ignored `docker-compose.override.yml`. If you remap 5173, add the new origin to `CORS_ALLOWED_ORIGINS`. The UI calls `http://localhost:8000`, set at build time through `VITE_API_BASE_URL`.

**The stack never gets past document-service / api-gateway does not start.**
document-service reports `503` on `/health` until `AZURE_STORAGE_CONNECTION_STRING` is set and parses. The placeholder from `.env.example` does not parse. `docker compose ps` and `docker compose logs <service>` show which dependency is unhealthy.

**Database authentication failed after changing a `*_DB_PASSWORD`.**
Postgres sets the password only when it creates the volume. Run `docker compose down -v` to recreate the volumes (this deletes the data), then `docker compose up`.

**`PRECONDITION_FAILED` from RabbitMQ.**
An old volume holds queues declared with different arguments. Run `docker compose down -v`.

**Azure OpenAI `400` about `temperature` / `top_p` or an unsupported parameter.**
GPT-5/6 reasoning deployments (such as `gpt-6-luna`) automatically receive `reasoning_effort="none"` and `max_completion_tokens`. If an older reasoning deployment (like `o3-mini`) still rejects `temperature`/`top_p` or `reasoning_effort="none"`, `app/llm.py` falls back cleanly, or you can deploy a standard chat model such as `gpt-4o-mini` / `gpt-6-luna`.

**`502 BLOB_STORAGE_UNAVAILABLE` on upload.**
Check the connection string, and that the container `bank-policies` exists in that storage account.

**Validate the Compose file without Docker running:** `docker compose --env-file .env.example config -q`.

---

## 10. Known limits

Event publishing is best effort after the DB commit (no transactional outbox). KYC starts `PENDING` on profile creation and requires `ADMIN` verification (`POST /customers/{id}/kyc`) before opening an account (no document-vision upload). Policy limits in the sample documents are explained by the AI, not enforced by banking code. Service-to-service trust relies on network isolation plus gateway header stripping. See [context/01 section 10](context/01-architecture.md).
