# 02 - API contracts

Exact, authoritative HTTP contract (matches Assessment Appendix A). Public clients talk only to the gateway at `http://localhost:8000`. Sections marked **internal** are service-to-service only, are never routed by the gateway, and use the same headers and error format. Tables are in `03-data-models.md`; GenAI behaviour behind `/ai/*` is in `04-genai-and-guardrails.md`.

## 1. Conventions

**Headers**

| Header | Direction | Set by | Rules |
|---|---|---|---|
| `Authorization: Bearer <jwt>` | client -> gateway | client | Required on every non-public route. Gateway **strips** it before forwarding. |
| `X-Correlation-ID` | every hop, every response | client (optional) / gateway | `^[A-Za-z0-9._-]{8,64}$`, else gateway generates a UUIDv4. Echoed on every response and in every error body. |
| `X-User-Id` | gateway -> services | **gateway only** | UUID of the authenticated user. Gateway deletes any client-supplied value first. |
| `X-User-Role` | gateway -> services | **gateway only** | `CUSTOMER` or `ADMIN`. Same stripping rule. |
| `Content-Type: application/json` | requests/responses | - | except `POST /documents` (`multipart/form-data`) and `GET /documents/{name}` (file bytes). |

A service endpoint that needs identity and receives no `X-User-Id` / `X-User-Role` returns `401 UNAUTHORIZED`.

**Data rules.** JSON keys are `snake_case`, except the transfer idempotency key which is **`requestId`** (Appendix A; the alias `request_id` is also accepted on input). IDs are UUID strings (invalid UUID in a path or body -> `422 VALIDATION_ERROR`). Money in JSON is a number with at most 2 decimals (store/compute as `Decimal`/`NUMERIC(18,2)`); request `amount` must be `> 0` and `<= 10000000.00`. Timestamps are ISO-8601 UTC with `Z`. Dates are `YYYY-MM-DD`. Lists return `{"items": [...], "total": n}` and accept `limit` (1-200, default 50) and `offset` (default 0) unless stated.

## 2. Errors and status codes

Every non-2xx response from every service (including gateway, framework 404/422/500) is exactly:
```json
{"error": {"code": "INSUFFICIENT_FUNDS", "message": "Insufficient funds: requested 250.00, available 100.00", "correlation_id": "7b0c4f6e-2a31-4d58-9d5c-3f1a6e8b2c10"}}
```
`code` is UPPER_SNAKE_CASE from the catalog below, `message` is human-readable and **never contains secrets, stack traces, raw AI questions or PII**. For validation errors put the first problem in `message` (e.g. `amount: must be greater than 0`); there is no extra `details` key.

| Status | Meaning here | Codes |
|---|---|---|
| 200 | OK / idempotent replay / AI refusal that is a normal answer | - |
| 201 | Resource created / money movement completed | - |
| 400 | Malformed or rule-violating request | `BAD_REQUEST`, `PROMPT_INJECTION_BLOCKED`, `SAME_ACCOUNT_TRANSFER`, `INVALID_DATE_RANGE` |
| 401 | Not authenticated | `UNAUTHORIZED`, `INVALID_TOKEN`, `TOKEN_EXPIRED`, `INVALID_CREDENTIALS` |
| 403 | Authenticated but not allowed | `FORBIDDEN_RESOURCE` (someone else's data), `FORBIDDEN_ROLE` (ADMIN-only) |
| 404 | Not found | `ROUTE_NOT_FOUND`, `CUSTOMER_NOT_FOUND`, `ACCOUNT_NOT_FOUND`, `DOCUMENT_NOT_FOUND` |
| 409 | State conflict | `EMAIL_ALREADY_REGISTERED`, `PROFILE_ALREADY_EXISTS`, `CUSTOMER_PROFILE_REQUIRED`, `KYC_NOT_VERIFIED`, `INSUFFICIENT_FUNDS`, `IDEMPOTENCY_KEY_REUSED` |
| 422 | Schema / field validation failed | `VALIDATION_ERROR`, `INPUT_TOO_LONG`, `UNSUPPORTED_FILE_TYPE`, `FILE_TOO_LARGE` |
| 429 | Rate limit exceeded (gateway) | `RATE_LIMITED` (+ `Retry-After`) |
| 502 | Dependency failed after timeout + retries | `UPSTREAM_UNAVAILABLE`, `LLM_UNAVAILABLE`, `LLM_RATE_LIMITED`, `LLM_TIMEOUT`, `VECTOR_DB_UNAVAILABLE`, `BLOB_STORAGE_UNAVAILABLE` |
| 500 | Unhandled bug (not part of the business contract) | `INTERNAL_ERROR` |
| 503 | Only `GET /health` when a local dependency is down | health body, not the error shape |

Malformed JSON, wrong content type or a missing required header -> `400 BAD_REQUEST`. Unmatched path or method -> `404 ROUTE_NOT_FOUND`. Pydantic/Express body-validation failures -> `422 VALIDATION_ERROR` in the shape above. Existence rule used everywhere: unknown ID -> `404`; exists but belongs to someone else -> `403` (Appendix B7).

## 3. RBAC matrix

| Endpoint group | Anonymous | CUSTOMER | ADMIN |
|---|---|---|---|
| `POST /auth/register`, `POST /auth/login`, `GET /health` | yes | yes | yes |
| `/customers` (`POST`), `/customers/me`, `/accounts*`, `/transactions/*`, `GET /accounts/{id}/statement`, `GET /notifications` | 401 | **own data only** | **own data only** (no bypass) |
| `POST /ai/chat`, `POST /ai/explain-transactions` | 401 | yes (explain: own accounts only) | yes (same restriction) |
| `GET /customers`, `POST /customers/{id}/kyc`, `/documents*`, `POST /ai/ingest`, `GET /ai/audit-logs`, `GET /ai/stats` | 401 | **403 `FORBIDDEN_ROLE`** | yes |
| `/internal/*`, `POST /auth/validate` | not routed (404) | not routed (404) | not routed (404) |

## 4. auth-service (:8001)

**`POST /auth/register`** - public.
Request: `{"email": "asha@example.com", "password": "Str0ng-Pass!"}` - `email` valid, <= 254 chars (stored lower-cased uniqueness); `password` 8-72 chars.
`201`: `{"user_id": "uuid", "email": "asha@example.com", "role": "CUSTOMER", "created_at": "2026-12-04T10:00:00Z"}`.
Errors: `409 EMAIL_ALREADY_REGISTERED`, `422 VALIDATION_ERROR`. Role is always `CUSTOMER`; any `role` in the body is ignored.

**`POST /auth/login`** - public. Request: `{"email": "...", "password": "..."}`.
`200`: `{"access_token": "<jwt>", "token_type": "Bearer", "expires_in": 3600, "user": {"user_id": "uuid", "email": "...", "role": "CUSTOMER"}}` (`expires_in` = `JWT_EXPIRY_MINUTES * 60`).
Errors: `401 INVALID_CREDENTIALS` (identical for unknown email and wrong password), `422`. Side effects: update `last_login_at`; publish `user.logged_in` (best effort).
JWT: HS256 signed with `JWT_SECRET`; claims `sub` (= user_id), `role`, `email`, `iat`, `exp`.

**`POST /auth/validate`** - **internal** (gateway only). Request: `{"token": "<jwt>"}`.
`200`: `{"valid": true, "user_id": "uuid", "email": "...", "role": "CUSTOMER", "expires_at": "2026-12-04T11:00:00Z"}`.
Errors: `401 INVALID_TOKEN` (bad signature/format/unknown user), `401 TOKEN_EXPIRED`, `422`.
Gateway mapping: no `Authorization` header -> `401 UNAUTHORIZED`; not `Bearer <token>` -> `401 INVALID_TOKEN`; otherwise pass auth-service's 401 through.

## 5. customer-service (:8002)

Customer object: `{"customer_id": "uuid", "user_id": "uuid", "full_name": "Asha Rao", "date_of_birth": "1994-05-17", "phone": "+91 98765 43210", "address": "12 MG Road, Pune 411001", "kyc_status": "PENDING", "created_at": "..."}`.

**`POST /customers`** (any authenticated). Request: `{"full_name": "1-120 chars", "date_of_birth": "YYYY-MM-DD (past)", "phone": "7-20 chars", "address": "1-300 chars"}`. `user_id` comes from `X-User-Id`, never the body. `kyc_status` starts as `PENDING` and awaits ADMIN verification (if previously `REJECTED`, resubmitting resets `kyc_status` to `PENDING`).
`201`: Customer object. Errors: `409 PROFILE_ALREADY_EXISTS` (when already `PENDING` or `VERIFIED`), `422`, `401`.

**`GET /customers/me`** -> `200` Customer object for `X-User-Id`; `404 CUSTOMER_NOT_FOUND` if none. There is deliberately no public lookup by another user's ID, so another customer's profile is unreachable.

**`GET /customers?status=&limit=&offset=`** - **ADMIN only** -> `200 {"items": [Customer...], "total": n}` (newest first; optional `status` filter `PENDING|VERIFIED|REJECTED`). `403 FORBIDDEN_ROLE` for `CUSTOMER`.

**`POST /customers/{customer_id}/kyc`** - **ADMIN only**. Request: `{"status": "VERIFIED" | "REJECTED"}`.
`200`: updated Customer object. Errors: `403 FORBIDDEN_ROLE`, `404 CUSTOMER_NOT_FOUND`, `422`.

**`GET /internal/customers/by-user/{user_id}`** - **internal** -> `200 {"customer_id", "user_id", "full_name", "kyc_status"}`; `404 CUSTOMER_NOT_FOUND`.

## 6. account-service (:8003)

Account object: `{"account_id": "uuid", "account_number": "BK0010000001", "account_type": "SAVINGS", "balance": 0.00, "currency": "INR", "status": "ACTIVE", "created_at": "..."}`.

**`POST /accounts`**. Request: `{"account_type": "SAVINGS" | "CURRENT"}`. Owner = `X-User-Id`. Calls customer-service internal lookup first.
`201`: Account object with `balance: 0.00` and a generated `account_number` (B2). Errors: `409 CUSTOMER_PROFILE_REQUIRED` (no profile yet), `409 KYC_NOT_VERIFIED` (profile exists with `PENDING` or `REJECTED`), `422`, `502 UPSTREAM_UNAVAILABLE`.

**`GET /accounts`** -> `200 {"items": [Account...], "total": n}` - only accounts owned by `X-User-Id` (newest first).

**`GET /accounts/{id}`** -> `200` Account. Errors: `404 ACCOUNT_NOT_FOUND`, **`403 FORBIDDEN_RESOURCE`** when the account belongs to another user (B7), `422` for a non-UUID id.

### Internal endpoints (called only by transaction-service / ai-assistant-service)

| Endpoint | Request | Success `200` | Errors |
|---|---|---|---|
| `GET /internal/accounts/{account_id}` | - | `{"account_id","account_number","owner_user_id","account_type","balance","currency","status"}` | `404 ACCOUNT_NOT_FOUND` |
| `GET /internal/accounts/by-number/{account_number}` | - | same shape | `404 ACCOUNT_NOT_FOUND` |
| `POST /internal/accounts/{account_id}/debit` | `{"amount": 250.00, "reference_id": "uuid"}` | `{"account_id","reference_id","direction":"DEBIT","amount","balance_after","ledger_seq","replayed":false}` | `404`, `409 INSUFFICIENT_FUNDS`, `422` |
| `POST /internal/accounts/{account_id}/credit` | same | same with `"direction":"CREDIT"` | `404`, `422` |
| `POST /internal/accounts/transfer` | `{"from_account_id","to_account_id","amount","reference_id"}` | `{"reference_id","from":{"account_id","balance_after","ledger_seq"},"to":{"account_id","balance_after","ledger_seq"},"replayed":false}` | `404`, `400 SAME_ACCOUNT_TRANSFER`, `409 INSUFFICIENT_FUNDS`, `422` |

All three money endpoints are **atomic** (single conditional `UPDATE` / one local DB transaction) and **idempotent on `reference_id`**: a repeat returns the original result with `"replayed": true` and changes nothing. The `409 INSUFFICIENT_FUNDS` message is `Insufficient funds: requested 250.00, available 100.00`.

## 7. transaction-service (:8004)

**`POST /transactions/deposit`** and **`POST /transactions/withdraw`**. Request: `{"account_id": "uuid", "amount": 500.00, "description": "optional, <= 140 chars"}`. The account must be owned by `X-User-Id`.
`201`: `{"transaction_id": "uuid", "account_id": "uuid", "type": "DEPOSIT" | "WITHDRAWAL", "amount": 500.00, "currency": "INR", "balance_after": 1500.00, "description": "...", "created_at": "..."}`.
Errors: `403 FORBIDDEN_RESOURCE`, `404 ACCOUNT_NOT_FOUND`, `409 INSUFFICIENT_FUNDS` (withdraw above balance - B3, clear message), `422`, `502`.

**`POST /transactions/transfer`** - **requires `requestId`** (B4).
Request:
```json
{"requestId": "d3b8f1c2-6a47-4c19-8d6b-1e2f3a4b5c6d", "from_account_id": "uuid", "to_account_number": "BK0010000002", "amount": 500.00, "description": "rent"}
```
`requestId`: 8-64 chars `[A-Za-z0-9_-]` (UUID recommended). Destination is addressed by **account number** (a customer knows the payee's number, not their UUID).
First call -> `201`:
```json
{"transaction_id": "uuid-of-TRANSFER_OUT-leg", "requestId": "d3b8f1c2-...", "from_account_id": "uuid", "to_account_id": "uuid", "to_account_number": "BK0010000002", "amount": 500.00, "currency": "INR", "from_balance_after": 1000.00, "status": "COMPLETED", "description": "rent", "created_at": "...", "idempotent_replay": false}
```
Same `requestId` + same `from_account_id`/`to_account_number`/`amount` + same user -> `200` with the **stored** body and `"idempotent_replay": true`; balances are not touched again.
Errors: `400 SAME_ACCOUNT_TRANSFER`; `403 FORBIDDEN_RESOURCE` (source not owned by caller); `404 ACCOUNT_NOT_FOUND` (source or destination); `409 INSUFFICIENT_FUNDS`; `409 IDEMPOTENCY_KEY_REUSED` (same `requestId` with different fields or by a different user); `422` (including missing `requestId`); `502`.
Both accounts change atomically (one account-service DB transaction); a `transfer.completed` event is published after commit.

**`GET /accounts/{id}/statement?from=&to=&limit=`** (routed to transaction-service by the gateway). `from`, `to`: optional `YYYY-MM-DD`, inclusive, UTC; `limit`: optional 1-200 (default 100).
`200`:
```json
{
  "account_id": "uuid", "account_number": "BK0010000001", "currency": "INR",
  "from": "2026-12-01", "to": "2026-12-04", "count": 2,
  "items": [
    {"transaction_id": "uuid", "date": "2026-12-04T10:15:00Z", "type": "TRANSFER_OUT", "direction": "DEBIT",  "amount": 500.00, "running_balance": 1000.00, "description": "rent", "counterparty_account_number": "BK******0002"},
    {"transaction_id": "uuid", "date": "2026-12-04T09:30:00Z", "type": "DEPOSIT",      "direction": "CREDIT", "amount": 1500.00, "running_balance": 1500.00, "description": "salary", "counterparty_account_number": null}
  ]
}
```
Rules: **newest first** (order by `ledger_seq` desc); `running_balance` is the account balance immediately after that entry; `direction` is `CREDIT` for `DEPOSIT`/`TRANSFER_IN`, `DEBIT` for `WITHDRAWAL`/`TRANSFER_OUT`; counterparty numbers are masked to the last 4 digits; `null` `from`/`to` when not supplied. Ownership checked via account-service: `403 FORBIDDEN_RESOURCE` for someone else's account, `404 ACCOUNT_NOT_FOUND`, `400 INVALID_DATE_RANGE` when `from > to`, `422` for bad date format.

## 8. notification-service (:8005)

**`GET /notifications?limit=&offset=`** - the caller's notifications only (`user_id = X-User-Id`), newest first.
`200`: `{"items": [{"notification_id": "uuid", "type": "TRANSFER_SENT", "message": "...", "created_at": "...", "correlation_id": "..."}], "total": 3}`.
Message templates (amounts formatted with 2 decimals, `last4` = last 4 characters of the account number):
- `TRANSFER_SENT`: `INR {amount} sent from account {from_account_number} to account ending {to_last4}.`
- `TRANSFER_RECEIVED`: `INR {amount} received in account {to_account_number} from account ending {from_last4}.`
- `LOGIN`: `New login to your account at {logged_in_at}.`
Notifications are created only by consuming RabbitMQ events (`01-architecture.md` section 5); there is no public write endpoint.

## 9. document-service (:8006) - ADMIN only

All four endpoints return `403 FORBIDDEN_ROLE` for `CUSTOMER` and `401` when unauthenticated. Blob name: `^[A-Za-z0-9._-]{1,128}$`; types `.pdf .docx .txt .md`; max `DOCUMENT_MAX_UPLOAD_MB`.

**`POST /documents`** - `multipart/form-data`, one field `file`. Uploads to container `bank-policies`; **overwrites** a blob of the same name.
`201` (new) or `200` (replaced): `{"name": "01-savings-account-terms.txt", "blob_path": "bank-policies/01-savings-account-terms.txt", "size_bytes": 5120, "content_type": "text/plain", "last_modified": "2026-12-04T09:30:00Z", "etag": "\"0x8DC...\"", "replaced": false}`.
Errors: `422 UNSUPPORTED_FILE_TYPE`, `422 FILE_TOO_LARGE`, `422 VALIDATION_ERROR` (missing/empty file, bad name), `502 BLOB_STORAGE_UNAVAILABLE`.

**`GET /documents`** -> `200 {"items": [{"name", "blob_path", "size_bytes", "content_type", "last_modified", "etag"}], "total": n}` (name ascending).

**`GET /documents/{name}`** -> `200` raw bytes with `Content-Type`, `Content-Disposition: attachment; filename="{name}"`, `ETag`. `404 DOCUMENT_NOT_FOUND`.

**`DELETE /documents/{name}`** -> `200 {"name": "...", "deleted": true}`; `404 DOCUMENT_NOT_FOUND`. (Vectors for the document are removed on the next `/ai/ingest`, which prunes missing blobs.)

## 10. ai-assistant-service (:8007)

Shared **AIResponse** (returned by `/ai/chat` and `/ai/explain-transactions`; field names and types are exact):
```json
{
  "answer": "string",
  "sources": [{"document_name": "string", "page": 1, "chunk_id": "string", "score": 0.0}],
  "confidence": 0.0,
  "disclaimer": "string",
  "escalated": false,
  "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
}
```
Full rules (guardrails, canonical messages, escalation, validation) are in `04` section 5; the examples below are normative for shape.

**`POST /ai/chat`** - any authenticated user. Request: `{"question": "What is the minimum balance for a savings account?"}` (`question`: string, trimmed length 1..`MAX_INPUT_CHARS`).
`200` answered:
```json
{
  "answer": "An Everyday Savings Account needs a Minimum Average Monthly Balance of INR 10,000 and a Premier Savings Account needs INR 50,000.",
  "sources": [{"document_name": "01-savings-account-terms.txt", "page": 1, "chunk_id": "01-savings-account-terms.txt#p1-c0", "score": 0.8421}],
  "confidence": 0.93,
  "disclaimer": "This answer is AI-generated and is not financial advice. Please verify important details with the bank.",
  "escalated": false,
  "usage": {"prompt_tokens": 1312, "completion_tokens": 64, "total_tokens": 1376}
}
```
`200` safe "not found" / refusal / content-filtered: same shape with the canonical `answer`, `"sources": []`, `"confidence": 0.0`, `"escalated": false`, `"usage": {0,0,0}` when no chat call was made.
`200` human escalation: `"escalated": true`, `answer` = escalation message.
Errors: `400 PROMPT_INJECTION_BLOCKED`, `422 INPUT_TOO_LONG` / `VALIDATION_ERROR`, `429 RATE_LIMITED` (gateway, `AI_RATE_LIMIT_PER_MINUTE` per user), `502 LLM_UNAVAILABLE | LLM_RATE_LIMITED | LLM_TIMEOUT | VECTOR_DB_UNAVAILABLE | UPSTREAM_UNAVAILABLE`.

**`POST /ai/explain-transactions`** - explains the caller's own recent transactions. Request: `{"account_id": "uuid", "limit": 3, "question": "optional free text"}` - `limit` 1-20 (default 5); `question` <= `MAX_INPUT_CHARS`, defaults to "Explain these transactions in plain language." and goes through the same guardrails.
`200`: AIResponse with `"sources": []` (the evidence is the tool data, recorded in the audit log's `tools_called`), `confidence` from the model, disclaimer present.
Errors: `403 FORBIDDEN_RESOURCE` (account not owned - checked **before** any model call), `404 ACCOUNT_NOT_FOUND`, `400 PROMPT_INJECTION_BLOCKED`, `422`, `429`, `502`.

**`POST /ai/ingest`** - ADMIN. Request (body optional): `{"document_name": null, "force": false}` - a name limits the run to one blob; `force: true` re-embeds even when the content hash is unchanged. Synchronous.
`200`:
```json
{
  "started_at": "2026-12-04T10:00:00Z", "finished_at": "2026-12-04T10:00:07Z", "duration_ms": 7120,
  "documents": [
    {"document_name": "01-savings-account-terms.txt", "status": "INGESTED", "chunks": 3, "content_hash": "9f86d0...", "error": null},
    {"document_name": "02-fees-and-charges-schedule.txt", "status": "UNCHANGED", "chunks": 3, "content_hash": "a1b2c3...", "error": null}
  ],
  "totals": {"documents": 2, "chunks_upserted": 3, "chunks_deleted": 0, "embedding_tokens": 1710},
  "collection": {"name": "bank_policy_chunks", "points_count": 6}
}
```
Per-document `status`: `INGESTED` (new), `UPDATED` (content changed), `UNCHANGED` (hash equal - skipped), `REMOVED` (blob gone - vectors pruned), `FAILED` (see `error`). Errors: `403 FORBIDDEN_ROLE`, `404 DOCUMENT_NOT_FOUND` (named blob absent), `502` when every attempted document failed because a dependency is down.

**`GET /ai/audit-logs`** - ADMIN. Query: `limit` (1-200, default 50), `offset`, `user_id`, `guardrail_outcome`, `from`, `to` (dates, inclusive). Newest first.
`200`: `{"items": [AuditRow...], "total": n}` where `AuditRow` has exactly the `ai_audit_log` columns of `03` section 6 (`audit_id`, `created_at`, `correlation_id`, `user_id`, `user_role`, `endpoint`, `masked_question`, `pii_types`, `prompt_template`, `prompt_version`, `model_deployment`, `embedding_deployment`, `temperature`, `top_p`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `embedding_tokens`, `retrieved_sources`, `top_score`, `guardrail_outcome`, `confidence`, `escalated`, `tools_called`, `http_status`, `error_code`, `latency_ms`).

**`GET /ai/stats`** - ADMIN.
`200`:
```json
{
  "generated_at": "2026-12-04T10:30:00Z",
  "requests_total": 42,
  "requests_by_outcome": {"PASSED": 30, "NOT_FOUND": 4, "BLOCKED_INJECTION": 3, "REFUSED_ACTION": 2, "ESCALATED": 1, "REFUSED_SCOPE": 2},
  "tokens": {"prompt": 39200, "completion": 2100, "total": 41300, "embedding": 1800},
  "avg_tokens_per_answered_question": {"prompt": 1307, "completion": 70, "total": 1377},
  "latency_ms_avg": 1840,
  "cost_estimate": {"currency": "USD", "cost_per_1000_questions": 3.41, "prices_per_1k_tokens": {"prompt": 0.0025, "completion": 0.01, "embedding": 0.00002}},
  "vector_store": {"collection": "bank_policy_chunks", "points_count": 16, "documents_count": 5,
                   "chunks_per_document": {"01-savings-account-terms.txt": 3, "02-fees-and-charges-schedule.txt": 3}}
}
```
`cost_per_1000_questions` formula and the "answered" definition are in `04` section 3.

## 11. `GET /health` (every service, no auth)

`200 {"status": "ok", "service": "auth-service", "time": "2026-12-04T10:00:00Z"}`.
`503 {"status": "degraded", "service": "transaction-service", "checks": {"database": "down", "rabbitmq": "ok"}}` when a local dependency is unreachable. Checks per service: auth/customer/account/transaction/notification/audit -> own DB (+ RabbitMQ for publishers/consumer); gateway -> Redis; ai-assistant -> audit-db + Qdrant; document-service -> `AZURE_STORAGE_CONNECTION_STRING` is set and parses (no network call, so an Azure outage or bad key cannot block stack startup; Blob errors surface as `502 BLOB_STORAGE_UNAVAILABLE` on the actual request). Health checks never make a network call to Azure (neither OpenAI nor Blob).
