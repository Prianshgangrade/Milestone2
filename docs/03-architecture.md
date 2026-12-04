# 03 - Architecture

An AI-enabled retail bank built from 8 microservices, run locally with `docker compose up`. Azure is used for exactly two things: **Azure OpenAI** (chat and embeddings) and **Azure Blob Storage** (container `bank-policies`). Exact contracts are in `context/01..04`. This document describes the system as built.

## 1. System diagram

```
             Browser UI (React, :5173)   /   Postman
                          | Authorization: Bearer <JWT>, X-Correlation-ID (optional)
                          v
             +---------------------------+  INCR+EXPIRE (MULTI)  +---------+
             | api-gateway :8000 (host)  |---------------------->|  redis  |
             | Node 20 / TS / Express    |   rl:ip:*, rl:ai:*    +---------+
             +------------+--------------+
  POST /auth/validate     |  strips Authorization/X-User-*; injects X-User-Id, X-User-Role, X-Correlation-ID
     +--------------------+-----------+--------------+---------------+---------------+
     v                    v           v              v               v               v
+-----------+   +-----------+  +-----------+  +--------------+  +-----------+  +----------------+
| auth      |   | customer  |  | account   |  | transaction  |  | document  |  | ai-assistant   |
|   :8001   |   |   :8002   |  |   :8003   |  |    :8004     |  |   :8006   |  |     :8007      |
+-----+-----+   +-----+-----+  +-----+-----+  +---+------+---+  +-----+-----+  +--+--+---+---+--+
      |               |    ^ REST    |   ^ REST    |      |            |           |  |   |   |
   auth-db      customer-db  \-------/   \---------/  transaction-db   v           |  |   |   v
      |                    (profile    (ownership, debit/      Azure Blob <--REST--+  |   |  Azure OpenAI
      |                     check)      credit/transfer)       bank-policies (docs)   |   |  (chat+embed)
      | publish user.logged_in            | publish transfer.completed          Qdrant  audit-db
      v                                   v                                  (REST to account-svc and
   +---------------------------------------------------------------+         transaction-svc for the tool)
   | RabbitMQ  exchange bank.events (topic) + DLX bank.events.dlx  |
   +------------------------------+--------------------------------+
                                  | consume transfer.completed, user.logged_in (manual ack, prefetch 10)
                                  v
                       +----------------------+
                       | notification :8005   |---> notif-db
                       | Node 20 / amqplib    |
                       +----------------------+
```

Only the gateway (8000) is published to the host. The Qdrant dashboard and the RabbitMQ UI are bound to `127.0.0.1`, and the demo UI is served on 5173.

## 2. Services, ports and data ownership

| Service | Port | Tech | Owns (only it may access) | Main code |
|---|---|---|---|---|
| api-gateway | 8000 | Node 20, TS, Express | Redis keys `rl:*` | `services/api-gateway/src/{app,routes,proxy,store}.ts` |
| auth-service | 8001 | Python 3.12, FastAPI | Postgres `auth-db` (`users`) | `app/main.py`, `security.py`, `events.py` |
| customer-service | 8002 | FastAPI | `customer-db` (`customers`) | `app/main.py` |
| account-service | 8003 | FastAPI | `account-db` (`accounts`, `balance_movements`) | `app/ledger.py`, `app/main.py` |
| transaction-service | 8004 | FastAPI | `transaction-db` (`idempotency_keys`, `transactions`) | `app/main.py`, `clients.py`, `events.py` |
| notification-service | 8005 | Node 20, TS, Express, amqplib | `notif-db` (`notifications`) | `src/consumer.ts`, `src/app.ts` |
| document-service | 8006 | FastAPI | Azure Blob container `bank-policies` | `app/blob_store.py`, `app/main.py` |
| ai-assistant-service | 8007 | FastAPI | Qdrant `bank_policy_chunks` + `audit-db` (`ai_audit_log`) | `app/chat.py`, `explain.py`, `ingest.py`, `guardrails.py`, `pii.py`, `llm.py`, `audit.py` |
| redis / rabbitmq / qdrant | 6379 / 5672, 15672 / 6333 | infra | counters / broker / vectors | - |

Rules: one `postgres:16-alpine` container per database, with the schema loaded from the owning service's `db/init.sql`. There are no cross-database foreign keys: IDs from other services are plain UUID "logical references". No service holds another service's DB URL. Cross-service data moves only over REST or RabbitMQ. All Python services share one tested `app/core.py`, which provides the error shape, JSON logging, correlation middleware, identity helpers, `http_call` with timeout and retry, and `/health`.

## 3. Gateway behaviour (first match wins)

The request pipeline in `app.ts` runs in this order: correlation ID, CORS, `/health`, route match (`404 ROUTE_NOT_FOUND`), per-IP limit, JWT validation via `auth-service POST /auth/validate` (retried on network errors and 502/503/504), ADMIN role check (`403 FORBIDDEN_ROLE`), per-user AI limit, then proxy with a per-route timeout.

| Route | Auth | Upstream |
|---|---|---|
| `POST /auth/register`, `POST /auth/login` | public | auth-service |
| `POST /customers`, `GET /customers/me` | JWT | customer-service |
| `GET /customers`, `POST /customers/{id}/kyc` | JWT, **ADMIN** | customer-service |
| `GET /accounts/{id}/statement` | JWT | **transaction-service** (matched before `/accounts`) |
| `* /accounts`, `GET /accounts/{id}` | JWT | account-service |
| `POST /transactions/*` | JWT | transaction-service |
| `GET /notifications` | JWT | notification-service |
| `* /documents[/{name}]`, `POST /ai/ingest`, `GET /ai/audit-logs`, `GET /ai/stats` | JWT, **ADMIN** | document-service / ai-assistant-service |
| `POST /ai/chat`, `POST /ai/explain-transactions` | JWT | ai-assistant-service (per-user AI limit) |
| `/internal/*`, `POST /auth/validate`, anything else | - | never routed: `404` |

Rate limits are fixed one-minute windows. AI routes share `rl:ai:{user_id}:{minute}` (`AI_RATE_LIMIT_PER_MINUTE`). Every other route uses `rl:ip:{ip}:{minute}` (`GLOBAL_RATE_LIMIT_PER_MINUTE`). Over the limit, the gateway returns `429 RATE_LIMITED` with `Retry-After` and `X-RateLimit-*`. If Redis is down the limiter fails open and logs an error. `GET /health` is answered before the limiter. Proxied GETs are retried once on connection error or timeout. POST and DELETE are never retried. An upstream 5xx not in our error shape becomes `502 UPSTREAM_UNAVAILABLE`.

## 4. Inter-service REST call graph

Every call carries `X-Correlation-ID`. Calls made for a user also forward `X-User-Id` and `X-User-Role`. Python services use `core.http_call` with timeout `INTERNAL_HTTP_TIMEOUT_SECONDS`, up to `INTERNAL_HTTP_MAX_RETRIES` retries and backoff `INTERNAL_HTTP_BACKOFF_SECONDS * 2^n`. They retry only on connection errors, timeouts and 502/503/504, never on a 4xx. When retries run out, the caller returns 502.

```
api-gateway         --POST /auth/validate-------------------------------> auth-service
account-service     --GET  /internal/customers/by-user/{uid}------------> customer-service
transaction-service --GET  /internal/accounts/{id} | /by-number/{n}-----> account-service
                    --POST /internal/accounts/{id}/debit|credit, /transfer (idempotent on reference_id)
ai-assistant        --GET  /internal/accounts/{id} (ownership)----------> account-service
                    --GET  /accounts/{id}/statement?limit= (user hdrs)--> transaction-service
                    --GET  /documents, /documents/{name} (ADMIN hdrs)---> document-service --> Azure Blob
                    --chat / embeddings (x-ms-client-request-id)--------> Azure OpenAI
```

## 5. Event flow (RabbitMQ)

The topology is declared idempotently, and byte-identically, by both publishers (auth-service and transaction-service, `app/events.py`) and by the consumer (`src/consumer.ts`), so start order does not matter.

| Item | Declaration |
|---|---|
| `bank.events` | exchange, topic, durable |
| `bank.events.dlx` -> `bank.events.dead` | fanout DLX, durable, and a durable queue bound with routing key `""` |
| `transfer.completed`, `user.logged_in` | durable queues, `{"x-dead-letter-exchange": "bank.events.dlx"}`, each bound to `bank.events` with its own name as the routing key |

Messages are persistent (`delivery_mode=2`), sent as `application/json`, with AMQP `correlation_id` and header `x-correlation-id`. The envelope is `{event_id, event_type, occurred_at, correlation_id, payload}`. Payloads carry no email or IP address. Publishing runs as a FastAPI `BackgroundTask` after the DB commit and after the response, with the correlation ID passed explicitly. A broker failure is logged (`event publish failed`) and never fails the API call. The consumer inserts with `ON CONFLICT (event_id, user_id) DO NOTHING`, so duplicates count as success. A malformed event is `nack(requeue=false)`, which sends it to the DLQ.

**Transfer sequence (B4, B6, B7)**

```
Client      Gateway        transaction-svc                 account-svc                RabbitMQ   notification-svc
  | POST /transactions/transfer {requestId,...}
  |---------->| validate JWT, inject X-User-*
  |           |------------->| 1 idempotency lookup (requestId): COMPLETED -> 200 stored body, replay=true
  |           |              | 2 GET /internal/accounts/{from} -> owner == X-User-Id? else 403
  |           |              | 3 GET /internal/accounts/by-number/{to} -> 404 if absent
  |           |              | 4 one local tx: idempotency_keys(PENDING) + TRANSFER_OUT/IN rows (PENDING)
  |           |              | 5 POST /internal/accounts/transfer ref=TRANSFER_OUT id --->| lock both rows in id order,
  |           |              |                                       conditional UPDATE,  | 2 balance_movements (unique ref)
  |           |              |<----------------------- balances + ledger_seq ------------| (repeat -> replayed:true)
  |           |              | 6 mark legs COMPLETED, store response, flip key PENDING->COMPLETED
  |<----------|<-------------| 7 201
  |           |              |-- (background) publish transfer.completed -->|---------->| TRANSFER_SENT + TRANSFER_RECEIVED rows
```

A `409 INSUFFICIENT_FUNDS` deletes the PENDING rows so the same `requestId` can be retried. A crash between steps 5 and 6 heals on retry: the retry finds the key PENDING and re-calls account-service with the same `reference_id`, which replays. Only the request that flips the key publishes the event. If notification-service is down, the durable queue holds the event and the transfer response is unaffected.

## 6. AI flows (ai-assistant-service)

**Ingestion (`POST /ai/ingest`, ADMIN), `app/ingest.py`.** List blobs via document-service, then download each one and compute its SHA-256. Compare with the `content_hash` stored in Qdrant. If unchanged and `force=false`, the result is `UNCHANGED`: no extraction or embedding happens, but the blob is still downloaded to compute the hash. Otherwise extract text (`.txt`/`.md` with `<<PAGE n>>` markers, `.pdf` with pypdf, `.docx` with python-docx) and split it into token windows (`CHUNK_SIZE_TOKENS`/`CHUNK_OVERLAP_TOKENS`, cl100k_base). Embed in batches of 16, check the vector dimension, upsert points with deterministic UUIDv5 IDs (7-field payload), then prune stale chunk IDs. Blobs that have disappeared are `REMOVED`. One document failing does not stop the others. One audit row is written per run. At 600/80, documents 01..05 produce 15 chunks (3 per document, computed offline with the same chunker). Confirm with `collection.points_count`.

**Chat guardrail pipeline (`POST /ai/chat`), `app/chat.py` + `app/audit.py`.**

```
 0 gateway: JWT + per-user AI rate limit ............................. 401 / 429 (not audited here)
 1 validate, trim, 1..MAX_INPUT_CHARS (reject, never truncate) ........ 422 -> INPUT_REJECTED
 2 G1 mask PII (card, national ID, phone, email) -> masked_question; raw text discarded
 3 G2 injection patterns on normalised masked text .................... 400 -> BLOCKED_INJECTION
 4 "talk to a human" ................................................... 200 escalated -> ESCALATED
 5 G3 action -> data access -> out of scope ........................... 200 canonical refusal, no model call
 6 embed masked question (G5 retries) .................................. 502 LLM_* / VECTOR_DB_UNAVAILABLE
 7 G4 Qdrant top-k >= SIMILARITY_THRESHOLD; no hit ..................... 200 NOT_FOUND, no chat call
 8 render RAG_PROMPT_TEMPLATE, chat (G5) ............................... content filter -> CONTENT_FILTERED
 9 parse + validate JSON, 1 repair retry ............................... still invalid -> ESCALATED
10 G4 grounding: found=false or no valid cited chunk ................... 200 NOT_FOUND
11 confidence < ESCALATION_CONFIDENCE_THRESHOLD ........................ 200 ESCALATED (answer discarded)
12 output PII scan, assemble AIResponse + G7 disclaimer ................ 200 PASSED
13 write audit row (fail-closed: no row -> 502, the answer is not returned)
```

**Function calling (`POST /ai/explain-transactions`), `app/explain.py`.**

```
Client -> ai-assistant: {account_id, limit, question?}
  G1/G2/G3 on question
  pre-check: account-svc GET /internal/accounts/{id} -> 404 ACCOUNT_NOT_FOUND | owner != X-User-Id -> 403 (no model call)
  chat #1 (tools=[get_recent_transactions], tool_choice forced) -> model returns tool_call(account_id, limit)
  for each tool_call (max 3):
     schema check (UUID, int 1..20 clamped, no extra keys)
     ownership check again (authoritative): missing == foreign -> abort, 200 DATA_ACCESS_REFUSAL, TOOL_DENIED
     transaction-svc GET /accounts/{id}/statement?limit= (re-checks ownership)
     tool message = minimal fields, masked account numbers, G1-masked descriptions cut to 60 chars
  chat #2 (tool_choice auto) -> {"answer","confidence"} validated (1 repair retry) -> AIResponse (sources: []) + audit row (tools_called)
```

The model never supplies `user_id` and never sees a foreign account's data, or even whether that account exists.

## 7. Correlation ID flow

1. The client may send `X-Correlation-ID`. The gateway keeps it if it matches `^[A-Za-z0-9._-]{8,64}$`, otherwise it generates a UUIDv4.
2. The gateway forwards it upstream, echoes it on every response (success and error), and puts it in every log line and error body.
3. Every service middleware stores it in context (Python `contextvars`, Node `AsyncLocalStorage`), echoes it and logs it.
4. Outgoing REST calls add the header. RabbitMQ messages carry it in the envelope, the AMQP `correlation_id` and the `x-correlation-id` header. The consumer restores it and stores it on the `notifications` row.
5. Azure OpenAI calls send `x-ms-client-request-id: <id>`. The audit row stores it, and the escalation message quotes it as the customer's reference.

Demo: send a transfer with a chosen ID, then `docker compose logs | grep <id>` shows gateway, auth-service, transaction-service, account-service and notification-service lines.

## 8. Deployment and startup order

`docker compose up` from a clean clone with a filled-in `.env`. Container health checks use the runtime already in each image (Python `urllib`, Node `fetch`, `pg_isready`, `redis-cli ping`, `rabbitmq-diagnostics ping`, a TCP check for Qdrant). Ordering uses `depends_on: service_healthy`:

| Tier | Starts after |
|---|---|
| 0 | 6 Postgres containers, redis, rabbitmq, qdrant |
| 1 | auth-service (auth-db, rabbitmq), customer-service, account-service, notification-service (notif-db, rabbitmq), document-service |
| 2 | transaction-service (transaction-db, rabbitmq, account-service), ai-assistant-service (audit-db, qdrant) |
| 3 | api-gateway (redis, auth-service and all of the above), then the UI |

`GET /health` returns 200 `{"status":"ok"}`, or 503 `degraded` when a **local** dependency is down. It never calls Azure, so a bad key cannot block startup. Each service also retries its first DB or broker connection for about 30 s. ai-assistant-service fails fast at startup on invalid config: overlap of at least the chunk size, `TOP_K*CHUNK_SIZE_TOKENS > 12000`, an out-of-range threshold, a missing template, or a Qdrant vector-size mismatch.

## 9. Known limits (stated honestly)

- **No transactional outbox.** An event publish can be lost if the broker is down at commit time. The failure is logged with the correlation ID.
- **Own-account transfers.** For a transfer between a user's own two accounts, `UNIQUE(event_id, user_id)` keeps only the `TRANSFER_SENT` notification.
- **Admin-in-the-loop KYC and unenforced limits.** Customer profiles start with `kyc_status = 'PENDING'` and must be verified (`VERIFIED`) by an `ADMIN` via `POST /customers/{id}/kyc` before opening an account (no document-vision upload). Policy limits in the documents are explained by the AI but not enforced by banking code. A debit on a `CLOSED` account would report `INSUFFICIENT_FUNDS`, but no endpoint can close an account.
- **Service-to-service trust.** Trust relies on network isolation plus gateway header stripping. In production this should be mTLS or signed service tokens.
- **Gateway limits.** The rate limiter fails open when Redis is down. The client IP is the socket address (`X-Forwarded-For` is ignored because the gateway is the edge). The proxy timeout covers time to response headers, not body streaming.
- **Ingestion.** It is synchronous (`GATEWAY_INGEST_TIMEOUT_SECONDS`) and downloads every blob to compare hashes.
- **AI quality signals.** Confidence is self-reported by the model. The scope check and injection patterns are heuristics: see [06-governance](06-governance.md). The API is stateless, with no conversation memory.
- **Consistency.** One Postgres per service means no cross-service transactions. Consistency comes from idempotent commands (`requestId`, `reference_id`) and write-ahead PENDING rows.
