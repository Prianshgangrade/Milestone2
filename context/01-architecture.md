# 01 - Architecture

Authoritative for: topology, ports, data ownership, who-calls-whom, events, correlation IDs, startup order. Endpoint details are in `02-api-contracts.md`, tables in `03-data-models.md`, GenAI internals in `04-genai-and-guardrails.md`.

## 1. System diagram

```
                     Client (Postman / simple web UI)
                                  |  Authorization: Bearer <JWT>, X-Correlation-ID (optional)
                                  v
                      +-------------------------+   INCR/EXPIRE   +---------+
                      |  api-gateway     :8000  |---------------->|  redis  |
                      |  Node.js + TS + Express |  (rate limits)  +---------+
                      +-----+-------------------+
   POST /auth/validate (JWT) |   routes + injects X-User-Id, X-User-Role, X-Correlation-ID
        +--------------------+------+-------------+--------------+--------------+------------+
        v                            v             v              v              v            v
 +--------------+            +-------------+ +-----------+ +--------------+ +-----------+ +----------------+
 | auth-service |            | customer-   | | account-  | | transaction- | | document- | | ai-assistant-  |
 |    :8001     |            | service     | | service   | | service      | | service   | | service        |
 +------+-------+            |    :8002    | |   :8003   | |    :8004     | |   :8006   | |     :8007      |
        |                    +------+------+ +-----+-----+ +---+------+---+ +-----+-----+ +-+---+----+--+--+
     auth-db                 customer-db      account-db        |      |         |         |   |    |  |
        |                                         ^             |  transaction-db |         |   |    |  |
        |                                         | REST        |                 v         |   |    |  v
        |   publish user.logged_in                +-------------+          Azure Blob       |   |    | Azure
        |                                                    publish        Storage         |   |    | OpenAI
        |                              transfer.completed       |        (bank-policies) <--+   |    | (chat +
        v                                                       v                           REST  |    | embeddings)
   +------------------------------------------------------------------+                  (read   v    v
   |  RabbitMQ   exchange bank.events (topic, durable)                |                  docs) Qdrant audit-db
   +---------------------------------+--------------------------------+
                                     | consume (queues transfer.completed, user.logged_in)
                                     v
                          +------------------------+
                          | notification-service   |----> notif-db
                          |         :8005          |
                          +------------------------+
```
Arrow rules: solid REST = synchronous with timeout + retry; RabbitMQ = asynchronous, fire-and-forget for the publisher. `ai-assistant-service` reads documents **through document-service**, never straight from Blob. Only document-service holds Blob write access.

## 2. Port and data-ownership matrix

| Service | Port (container) | Tech | Owns (and only it may access) | Published to host |
|---|---|---|---|---|
| api-gateway | 8000 | Node 20, TypeScript, Express | Redis keys `rl:*` | **yes** `8000` |
| auth-service | 8001 | Python 3.12, FastAPI | Postgres `auth-db` (db `auth_db`) | no |
| customer-service | 8002 | Python 3.12, FastAPI | Postgres `customer-db` (db `customer_db`) | no |
| account-service | 8003 | Python 3.12, FastAPI | Postgres `account-db` (db `account_db`) | no |
| transaction-service | 8004 | Python 3.12, FastAPI | Postgres `transaction-db` (db `transaction_db`) | no |
| notification-service | 8005 | Node 20, TypeScript, Express, amqplib | Postgres `notif-db` (db `notif_db`) | no |
| document-service | 8006 | Python 3.12, FastAPI | Azure Blob container `bank-policies` | no |
| ai-assistant-service | 8007 | Python 3.12, FastAPI | Qdrant collection `bank_policy_chunks` + Postgres `audit-db` (db `audit_db`) | no |
| redis | 6379 | redis:7 | gateway rate-limit counters | no |
| rabbitmq | 5672 / 15672 | rabbitmq:3.13-management | exchange `bank.events` | UI `127.0.0.1:15672` |
| qdrant | 6333 / 6334 | qdrant/qdrant (pinned) | collection data | dashboard `127.0.0.1:6333` |

Rules: (1) one Postgres container per DB, image `postgres:16-alpine`, schema loaded from the owning service's `db/init.sql` mounted at `/docker-entrypoint-initdb.d/`; (2) no service holds another service's DB URL (see env matrix, section 9); (3) no cross-DB foreign keys - references to other services' IDs are plain UUID columns ("logical references"); (4) to debug a service from the host, add `ports:` in a git-ignored `docker-compose.override.yml`; (5) pin all image tags; (6) named Docker volumes for Postgres/Qdrant/RabbitMQ data.

Recommended libraries (not mandated): Python - FastAPI, Pydantic v2, SQLAlchemy 2 + psycopg, httpx, bcrypt, PyJWT, aio-pika/pika, openai (`AzureOpenAI`), azure-storage-blob, qdrant-client, tiktoken, pyyaml, pypdf, python-docx, pytest. Node - express, pg, amqplib, ioredis, http-proxy-middleware (or fetch), jest/vitest.

## 3. Gateway routing table

The gateway is the only entry point. It (a) assigns/validates `X-Correlation-ID`, (b) for non-public routes calls `POST {AUTH_SERVICE_URL}/auth/validate`, (c) deletes client-sent `Authorization`, `X-User-Id`, `X-User-Role` before forwarding, (d) injects trusted `X-User-Id` / `X-User-Role`, (e) enforces role for ADMIN routes, (f) enforces rate limits, (g) proxies with timeout. Match top to bottom; first match wins.

| Method + path | Auth | Role | Upstream | Timeout env |
|---|---|---|---|---|
| `GET /health` | public | - | gateway itself | - |
| `POST /auth/register`, `POST /auth/login` | public | - | auth-service | `GATEWAY_PROXY_TIMEOUT_SECONDS` |
| `* /customers` (`POST` any JWT, `GET` **ADMIN**), `GET /customers/me` | JWT | `POST`/`me`: any; `GET /customers`: **ADMIN** | customer-service | same |
| `POST /customers/{id}/kyc` | JWT | **ADMIN** | customer-service | same |
| `GET /accounts/{id}/statement` | JWT | any | **transaction-service** (matched before `/accounts`) | same |
| `* /accounts`, `GET /accounts/{id}` | JWT | any | account-service | same |
| `POST /transactions/*` | JWT | any | transaction-service | same |
| `GET /notifications` | JWT | any | notification-service | same |
| `* /documents`, `* /documents/{name}` | JWT | **ADMIN** | document-service | same |
| `POST /ai/ingest` | JWT | **ADMIN** | ai-assistant-service | `GATEWAY_INGEST_TIMEOUT_SECONDS` |
| `GET /ai/audit-logs`, `GET /ai/stats` | JWT | **ADMIN** | ai-assistant-service | `GATEWAY_AI_PROXY_TIMEOUT_SECONDS` |
| `POST /ai/chat`, `POST /ai/explain-transactions` | JWT | any | ai-assistant-service | `GATEWAY_AI_PROXY_TIMEOUT_SECONDS` |
| `/internal/*`, `POST /auth/validate`, anything else | - | - | **never routed** -> `404 ROUTE_NOT_FOUND` | - |

Rate limiting (Redis, fixed window, key `rl:{scope}:{id}:{epoch_minute}`, `INCR` then `EXPIRE 70`): `/ai/chat` and `/ai/explain-transactions` share one counter per `user_id`, limit `AI_RATE_LIMIT_PER_MINUTE`; every other route is limited per client IP at `GLOBAL_RATE_LIMIT_PER_MINUTE`. Over the limit -> `429 RATE_LIMITED` with headers `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`. If Redis is unreachable, log an error and let the request through.
Upstream failure (connect error, timeout, 5xx from upstream with no body of our shape) -> `502 UPSTREAM_UNAVAILABLE`. The gateway retries a failed **GET once**; it never retries POST/DELETE.

## 4. Inter-service REST call graph

All calls carry `X-Correlation-ID`; calls made on behalf of a user also forward `X-User-Id` and `X-User-Role`. Defaults: timeout `INTERNAL_HTTP_TIMEOUT_SECONDS`, up to `INTERNAL_HTTP_MAX_RETRIES` retries, backoff `INTERNAL_HTTP_BACKOFF_SECONDS * 2^n`, retry only on connect error / timeout / 502 / 503 / 504, **never on 4xx**. Exhausted -> caller returns `502`.

| Caller | Callee | Call | Why | Retry-safe because |
|---|---|---|---|---|
| api-gateway | auth-service | `POST /auth/validate` | JWT validation on every protected request | read-only |
| account-service | customer-service | `GET /internal/customers/by-user/{user_id}` | profile must exist before an account is opened | GET |
| transaction-service | account-service | `GET /internal/accounts/{id}`, `GET /internal/accounts/by-number/{n}` | ownership + destination lookup | GET |
| transaction-service | account-service | `POST /internal/accounts/{id}/debit`, `/credit`, `POST /internal/accounts/transfer` | move money atomically | idempotent via `reference_id` |
| ai-assistant-service | account-service | `GET /internal/accounts/{id}` | tool ownership check | GET |
| ai-assistant-service | transaction-service | `GET /accounts/{id}/statement?limit=` (forwarded user headers) | `get_recent_transactions` tool data | GET |
| ai-assistant-service | document-service | `GET /documents`, `GET /documents/{name}` (forwarded ADMIN headers) | ingestion reads blobs | GET |

Non-REST dependencies: transaction-service and auth-service -> RabbitMQ (publish); notification-service <- RabbitMQ (consume); ai-assistant-service -> Azure OpenAI, Qdrant, audit-db; document-service -> Azure Blob Storage. Azure OpenAI has its own timeout/retry rules (`04`, G5).

## 5. RabbitMQ topology

| Item | Value |
|---|---|
| Exchange | `bank.events` - type `topic`, durable |
| Dead-letter exchange | `bank.events.dlx` (fanout, durable) -> queue `bank.events.dead` |
| Queue 1 | `transfer.completed` - durable, bound to `bank.events` with routing key `transfer.completed`, `x-dead-letter-exchange=bank.events.dlx` |
| Queue 2 | `user.logged_in` - durable, bound to `bank.events` with routing key `user.logged_in`, same DLX |
| Publishers | `transaction-service` -> `transfer.completed`; `auth-service` -> `user.logged_in` |
| Consumer | `notification-service` consumes both queues (manual ack, prefetch 10) |

Declare the exchange, queues, bindings and DLX **idempotently on startup in every publisher and the consumer** (so start order does not matter). Messages: `delivery_mode=2` (persistent), `content_type=application/json`, AMQP `correlation_id` property = the request's correlation ID, plus header `x-correlation-id`.

Envelope (all events):
```json
{
  "event_id": "uuid-v4",
  "event_type": "transfer.completed",
  "occurred_at": "2026-12-04T10:15:00Z",
  "correlation_id": "uuid-v4",
  "payload": { }
}
```
`transfer.completed` payload:
```json
{
  "transaction_id": "uuid (the TRANSFER_OUT leg)",
  "requestId": "client idempotency key",
  "from_user_id": "uuid", "to_user_id": "uuid",
  "from_account_id": "uuid", "from_account_number": "BK0010000001",
  "to_account_id": "uuid",   "to_account_number": "BK0010000002",
  "amount": 500.00, "currency": "INR",
  "completed_at": "2026-12-04T10:15:00Z"
}
```
`user.logged_in` payload: `{ "user_id": "uuid", "logged_in_at": "2026-12-04T10:15:00Z" }` (no email or IP - keep PII out of the broker).

Delivery semantics: at-least-once. Consumer inserts with `UNIQUE (event_id, user_id)` and treats a duplicate as success (idempotent). Handler error -> `nack(requeue=false)` -> DLQ. Publishing is **best effort after the DB commit**: if the broker is down the publisher logs an error with the correlation ID and the API call still succeeds (accepted limitation; a transactional outbox is the production fix). If notification-service is down, the durable queues hold the messages and it catches up on restart - the transfer API never waits for it (acceptance check B6).

## 6. Correlation ID flow

1. Client may send `X-Correlation-ID`. Gateway accepts it only if it matches `^[A-Za-z0-9._-]{8,64}$`; otherwise it generates a UUIDv4.
2. Gateway sets it on the proxied request and on **every response** (success and error), and logs it.
3. Every service has a middleware that reads the header (generating one if absent, e.g. when called directly in tests), stores it in request-scoped context (Python `contextvars`, Node `AsyncLocalStorage`), echoes it on the response, and injects it in every log line and every error body.
4. Every outgoing REST call (httpx / fetch) adds `X-Correlation-ID` from context.
5. Every published event carries it in the envelope, AMQP `correlation_id` and header `x-correlation-id`; the consumer restores it into context and logs it; the notification row stores it (`correlation_id`).
6. Azure OpenAI calls send `x-ms-client-request-id: <correlation id>`; the audit log row stores it.
7. Log line shape: `{"timestamp":"...","level":"INFO","service":"transaction-service","correlation_id":"...","message":"transfer completed","method":"POST","path":"/transactions/transfer","status":201,"duration_ms":84,"user_id":"..."}`.

Demo proof: send one transfer with a chosen `X-Correlation-ID`, then `docker compose logs | grep <id>` shows gateway -> auth-service -> transaction-service -> account-service -> notification-service lines.

## 7. Key flows

**Transfer (B4, B6, B7).** Client -> gateway (JWT ok, ID injected) -> transaction-service: (1) idempotency lookup on `requestId`; (2) GET source account from account-service, check `owner_user_id == X-User-Id` (else 403); (3) GET destination by account number (404 if absent); (4) one local DB transaction inserts `idempotency_keys(PENDING)` + two `transactions(PENDING)` rows (TRANSFER_OUT, TRANSFER_IN); (5) `POST /internal/accounts/transfer` with `reference_id` = TRANSFER_OUT `transaction_id` - account-service debits and credits in **one** local DB transaction (row locks in id order, conditional `UPDATE ... WHERE balance >= amount`) and records `balance_movements` rows unique on `(reference_id, account_id, direction)`; (6) on success mark rows `COMPLETED` with `balance_after` and `ledger_seq`, store the response in `idempotency_keys`; only the request that flips PENDING -> COMPLETED publishes `transfer.completed`; (7) respond `201`. Repeating the same `requestId` returns the stored response (`200`, `idempotent_replay: true`) and never debits twice. A crash between (5) and (6) is healed by a retry: it finds PENDING, re-calls account-service with the same `reference_id`, which replays instead of re-applying. A definite business failure (409 `INSUFFICIENT_FUNDS`) deletes the PENDING rows so nothing is left behind.

**Deposit / withdraw.** Same write-ahead pattern without the idempotency table: insert a PENDING row, call account-service `credit`/`debit` with `reference_id = transaction_id`, mark COMPLETED with `balance_after`; on `INSUFFICIENT_FUNDS` delete the row and return 409.

**Ingestion (`POST /ai/ingest`, ADMIN).** ai-assistant -> document-service list + fetch each blob -> extract text -> chunk -> embed with Azure OpenAI -> upsert into Qdrant (details and re-ingestion rules in `04` section 2) -> audit row.

**Chat (`POST /ai/chat`).** gateway rate limit -> guardrail pipeline -> embed question -> Qdrant top-k with threshold -> prompt template -> Azure OpenAI chat -> validate -> response with sources and disclaimer -> audit row (`04` section 1).

**Explain transactions (`POST /ai/explain-transactions`).** ownership pre-check -> Azure OpenAI with tool `get_recent_transactions` -> service validates ownership again, fetches via transaction-service -> model explains -> response + audit row (`04` section 6).

## 8. Startup order and health checks (Compose)

Every service exposes `GET /health`. Container health checks use the runtime already in the image (no curl): Python `python -c "import urllib.request as u; u.urlopen('http://localhost:PORT/health')"`; Node `node -e "fetch('http://localhost:PORT/health').then(r=>process.exit(r.ok?0:1))"`; Postgres `pg_isready -U $USER -d $DB`; Redis `redis-cli ping`; RabbitMQ `rabbitmq-diagnostics -q ping`; Qdrant TCP check on 6333.

| Tier | Starts (waits for `service_healthy` of) |
|---|---|
| 0 | all six Postgres containers, redis, rabbitmq, qdrant |
| 1 | auth-service (auth-db, rabbitmq), customer-service (customer-db), account-service (account-db), notification-service (notif-db, rabbitmq), document-service |
| 2 | transaction-service (transaction-db, rabbitmq, account-service), ai-assistant-service (audit-db, qdrant) |
| 3 | api-gateway (redis, auth-service, and all services above) |

`/health` response: `200 {"status":"ok","service":"<name>","time":"<ISO-8601 UTC>"}` when ready; `503 {"status":"degraded","service":"<name>","checks":{"database":"down"}}` when a **local** dependency (own DB, broker, Qdrant, Redis) is unreachable. `/health` never makes a network call to Azure (OpenAI or Blob: no cost, no flakiness, and an Azure outage or bad key cannot block stack startup) and never requires auth. Services must also retry their first DB/broker connection for ~30 s so start order is forgiving.

## 9. Environment variable ownership (who may read what)

| Variables | Read only by |
|---|---|
| `AUTH_DB_*` | auth-service, `auth-db` container |
| `CUSTOMER_DB_*` / `ACCOUNT_DB_*` / `TRANSACTION_DB_*` / `NOTIF_DB_*` / `AUDIT_DB_*` | the matching service and its Postgres container |
| `JWT_SECRET`, `JWT_ALGORITHM`, `JWT_EXPIRY_MINUTES`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` | auth-service |
| `REDIS_URL`, `AI_RATE_LIMIT_PER_MINUTE`, `GLOBAL_RATE_LIMIT_PER_MINUTE`, `GATEWAY_*`, `CORS_ALLOWED_ORIGINS` | api-gateway (CORS: allow those origins, headers `Authorization, Content-Type, X-Correlation-ID`, expose `X-Correlation-ID, Retry-After, X-RateLimit-Limit, X-RateLimit-Remaining`) |
| `AZURE_STORAGE_*`, `DOCUMENT_*` | document-service |
| `AZURE_OPENAI_*`, `COST_PER_1K_*`, `CHUNK_*`, `TOP_K`, `SIMILARITY_THRESHOLD`, `TOKENIZER_ENCODING`, `TEMPERATURE`, `TOP_P`, `MAX_*`, `TX_EXPLAIN_*`, `RAG_PROMPT_TEMPLATE`, `PROMPTS_DIR`, `ESCALATION_CONFIDENCE_THRESHOLD`, `QDRANT_*` | ai-assistant-service |
| `RABBITMQ_*` | auth-service, transaction-service, notification-service, rabbitmq container |
| `*_SERVICE_URL`, `INTERNAL_HTTP_*` | any service that calls another (per section 4) |
| `LOG_LEVEL` | all |

## 10. Known limits (state them honestly in the viva)

Event publish is not transactional with the DB commit (no outbox). KYC starts `PENDING` on profile creation and requires **ADMIN** approval (`VERIFIED`) before opening an account (no document-vision upload). Policy limits in the sample documents (daily limits, minimum balance, fees) are **not enforced by banking code** - the AI only explains them. Service-to-service trust relies on network isolation plus gateway header stripping (production: mTLS or signed service tokens). One Postgres per service means no cross-service transactions; consistency is achieved by idempotent commands and write-ahead records.
