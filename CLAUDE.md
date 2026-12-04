# CLAUDE.md - bank-genai-capstone (EY AI Training, Assessment 2)

Master operating manual. Loaded every session; it overrides default habits. Detailed, exact specs live in `context/` and are read **on demand** (section 7). When this file and a `context/` file disagree, stop and ask - do not guess.

## 1. What we are building
An AI-enabled retail bank on **8 microservices**, run locally with **one command** (`docker compose up`). Azure is used for exactly two things: **Azure OpenAI** (chat + embeddings) and **Azure Blob Storage** (container `bank-policies`). Qdrant is the local vector DB; RabbitMQ is the broker; Redis backs gateway rate limiting. Marks are weighted to microservice design and GenAI quality, **not** banking complexity.

| # | Service | Port | Stack | Own data store |
|---|---|---|---|---|
| 1 | api-gateway | 8000 | Node.js + TypeScript + Express | Redis (rate limit only) |
| 2 | auth-service | 8001 | Python + FastAPI | Postgres `auth-db` |
| 3 | customer-service | 8002 | Python + FastAPI | Postgres `customer-db` |
| 4 | account-service | 8003 | Python + FastAPI | Postgres `account-db` |
| 5 | transaction-service | 8004 | Python + FastAPI | Postgres `transaction-db` |
| 6 | notification-service | 8005 | Node.js + TypeScript + Express + amqplib | Postgres `notif-db` |
| 7 | document-service | 8006 | Python + FastAPI | Azure Blob `bank-policies` |
| 8 | ai-assistant-service | 8007 | Python + FastAPI | Qdrant + Postgres `audit-db` |

Only `api-gateway:8000` is published to the host (plus Qdrant dashboard 6333 and RabbitMQ UI 15672 bound to 127.0.0.1). Every other port is container-internal.

## 2. Non-negotiable gates (violating ANY of these fails the assessment)
1. **No secrets in code or Git.** Keys, connection strings, passwords, JWT secret come only from environment variables. Only `.env.example` (placeholders) is committed; `.env` is git-ignored. Never print or log a secret.
2. **Azure OpenAI only** for chat and embeddings. No OpenAI.com endpoint, no Hugging Face / sentence-transformers / local LLMs. (`tiktoken` for counting tokens locally is fine; the `openai` package may be used only as `AzureOpenAI`.)
3. **Azure Blob Storage only** (`bank-policies`) for RAG source documents. Ingestion reads blobs (via document-service); documents are never read from local disk at runtime.
4. **Database per service, strictly.** One Postgres container per service, no shared DB, no cross-DB queries, no cross-DB foreign keys, no DB links. Cross-service data moves only via REST or RabbitMQ events.
5. **`GET /health` on every service** (incl. gateway). 200 `{"status":"ok",...}` when ready, 503 when a local dependency is down.
6. **Structured JSON errors everywhere:** `{"error": {"code": "...", "message": "...", "correlation_id": "..."}}`. Framework defaults (FastAPI 422 body, Express HTML errors) must be overridden to this shape.
7. **`X-Correlation-ID` on every hop:** gateway creates it if missing; every service reads it, puts it in every log line, forwards it on every outgoing REST call and RabbitMQ message, and returns it in responses and error bodies.
8. **Inter-service REST has timeouts and retries** (`INTERNAL_HTTP_TIMEOUT_SECONDS`, `INTERNAL_HTTP_MAX_RETRIES`, backoff). Retry only GETs and idempotent POSTs; map exhausted failures to `502`.
9. **GenAI governance is code, not documentation:** the 7 guardrails, audit log, per-user AI rate limit, escalation path and token logging in `context/04-genai-and-guardrails.md` are mandatory.
10. **One command from a clean clone:** `docker compose up` with health checks and startup ordering must bring up everything.

## 3. Security and RBAC
- Roles: `CUSTOMER` and `ADMIN`. Self-registration creates `CUSTOMER` only; the `ADMIN` is seeded from `ADMIN_EMAIL` / `ADMIN_PASSWORD`.
- The gateway validates the JWT via `auth-service POST /auth/validate`, **strips** any client-sent `X-User-Id` / `X-User-Role` / `Authorization`, and injects trusted `X-User-Id` + `X-User-Role`. Downstream services trust only those headers and are never published to the host. `/internal/*` and `/auth/validate` are never routed by the gateway.
- **Ownership (no admin bypass):** a user may read/act on only their own profile, accounts, transactions, notifications and AI explanations. Another user's account or transactions -> `403 FORBIDDEN_RESOURCE`. `ADMIN` gets no extra access to customer financial data.
- **ADMIN-only:** every `document-service` endpoint (`/documents*`), `POST /ai/ingest`, `GET /ai/audit-logs`, `GET /ai/stats`. A `CUSTOMER` gets `403 FORBIDDEN_ROLE`. Enforce in the service (authoritative) and in the gateway route table.
- Passwords: bcrypt-hashed. JWT: HS256, claims `sub`, `role`, `email`, `iat`, `exp`. `user_id` for any data access comes from `X-User-Id` - **never** from a request body or from LLM output.
- Never log: passwords, tokens, secrets, request bodies, raw AI questions, PII (card, 12-digit national ID, phone, email).

## 4. Cross-cutting conventions
- **Logs:** one JSON object per line to stdout: `timestamp, level, service, correlation_id, message` + `method, path, status, duration_ms` on access lines (+ `user_id` when known).
- **Errors:** status set is `200 201 400 401 403 404 409 422 429 502` (plus `500` unhandled, `503` health only). Error-code catalog is in `context/02-api-contracts.md`.
- **Config:** env vars only; names exactly as in `.env.example`. Add a new variable there first (placeholder value), then use it.
- **JSON naming:** `snake_case` on the wire; the single exception is the transfer idempotency key `requestId` (Assessment Appendix A).
- **Schema:** each DB schema is created from `services/<svc>/db/init.sql` (copied from `context/03-data-models.md`).
- **Simplicity (user preference):** this is a training capstone. Keep the **contract exact** but implement the simplest thing that satisfies it - no production hardening beyond what is specified, one small test per feature ID, reuse code instead of rewriting.

## 5. Working protocol (every session)
1. **Read `harness/features.json` and `harness/progress.md` before writing any code.** If either is missing, stop and ask the user to generate the harness - do not invent it.
2. **One service at a time.** Pick the next feature(s) with `"passes": false`; read the relevant `context/` files; do not start another service until the current one is done and committed.
3. Build -> run its tests **locally** -> only then set that feature's `"passes": true`. Never flip a flag without a passing test or a verified manual check; never edit a feature's `id` or description.
4. **Atomic Git commits, one per service** (or per coherent feature inside one service): `feat(auth-service): register, login, validate`. Never commit `.env`, keys, or `node_modules`. Do not push or open PRs unless asked.
5. Update `harness/progress.md` at the end of each session: what was done, what is next, any blocker or deviation from `context/`.
6. Contract change needed? Update the `context/` file **first**, tell the user, then code.

## 6. Repository map (target layout)
```
CLAUDE.md  .gitignore  .env.example  docker-compose.yml  README.md
context/   01-architecture  02-api-contracts  03-data-models  04-genai-and-guardrails
harness/   features.json  progress.md
services/  api-gateway  auth-service  customer-service  account-service
           transaction-service  notification-service  document-service  ai-assistant-service
prompts/   rag_v1_plain.yaml  rag_v2_structured.yaml  rag_v3_fewshot.yaml  tx_explain_v1.yaml
sample-docs/  01..05 policy docs  +  06-fixed-deposit-policy.txt (live-demo upload)
eval/      eval_set.json        docs/  01-use-cases ... 06-governance, 05-experiments
postman/
```

## 7. Read on demand
| When you are working on... | Read |
|---|---|
| Any service (ports, DB ownership, call graph, events, correlation flow, startup order) | `context/01-architecture.md` |
| Any endpoint, header, status code, error code | `context/02-api-contracts.md` |
| Any SQL table or the Qdrant payload | `context/03-data-models.md` |
| ai-assistant-service, prompts, guardrails, audit log, evaluation | `context/04-genai-and-guardrails.md`, `eval/eval_set.json` |
| Uploading / ingesting documents, demo script | `sample-docs/` (`06-` is reserved for live demo step 13) |

## 8. Definition of done (per service)
Dockerfile builds; container passes its compose health check; `GET /health` works; all errors use the structured shape; `X-Correlation-ID` appears in its logs; its endpoints match `context/02`; its tables match `context/03`; tests pass locally; `features.json` updated; one atomic commit.

## 9. Do not
Add a service, a second LLM provider, or a shared database. Call another service's database. Hardcode a deployment name, key, URL or threshold. Put AI prompts inline in code (they live in `prompts/`). Let the model supply `user_id`. Return an AI answer that lacks a source (RAG) or the disclaimer. Skip the audit log write.
