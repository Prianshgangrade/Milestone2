# 03 - Data models

Authoritative for every table and for the Qdrant payload. Each Postgres schema below is saved verbatim as `services/<service>/db/init.sql` and loaded by the service's own Postgres container on first start. **No cross-database foreign keys**: IDs that point at another service's data are plain `UUID` "logical references" with a comment. Use Postgres 16 (`gen_random_uuid()` is built in). All timestamps are `TIMESTAMPTZ` in UTC. Money is `NUMERIC(18,2)`, currency `INR`.

| Database (container / db name) | Owner | Tables |
|---|---|---|
| `auth-db` / `auth_db` | auth-service | `users` |
| `customer-db` / `customer_db` | customer-service | `customers` |
| `account-db` / `account_db` | account-service | `accounts`, `balance_movements` |
| `transaction-db` / `transaction_db` | transaction-service | `idempotency_keys`, `transactions` |
| `notif-db` / `notif_db` | notification-service | `notifications` |
| `audit-db` / `audit_db` | ai-assistant-service | `ai_audit_log` |
| Qdrant collection `bank_policy_chunks` | ai-assistant-service | vectors + payload |
| Azure Blob container `bank-policies` | document-service | blobs (no SQL) |

## 1. auth-db - `services/auth-service/db/init.sql`

```sql
CREATE TABLE users (
    user_id        UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    email          VARCHAR(254) NOT NULL,
    password_hash  VARCHAR(100) NOT NULL,                 -- bcrypt, never the password
    role           VARCHAR(10)  NOT NULL CHECK (role IN ('CUSTOMER', 'ADMIN')),
    is_active      BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT now(),
    last_login_at  TIMESTAMPTZ
);
CREATE UNIQUE INDEX ux_users_email_lower ON users (lower(email));
```
Startup seed (code, not SQL): if no user with `ADMIN_EMAIL` exists, insert one with role `ADMIN` and bcrypt(`ADMIN_PASSWORD`). Registration always inserts `CUSTOMER`.

## 2. customer-db - `services/customer-service/db/init.sql`

```sql
CREATE TABLE customers (
    customer_id    UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id        UUID         NOT NULL UNIQUE,          -- logical ref -> auth-db.users.user_id
    full_name      VARCHAR(120) NOT NULL,
    date_of_birth  DATE         NOT NULL,                  -- "must be in the past" is validated by the API (422)
    phone          VARCHAR(20)  NOT NULL,
    address        TEXT         NOT NULL,
    kyc_status     VARCHAR(10)  NOT NULL DEFAULT 'PENDING'
                   CHECK (kyc_status IN ('PENDING', 'VERIFIED', 'REJECTED')),   -- admin-in-the-loop verification
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);
```

## 3. account-db - `services/account-service/db/init.sql`

```sql
CREATE SEQUENCE account_number_seq START 10000001;

CREATE TABLE accounts (
    account_id      UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
    account_number  VARCHAR(12)   NOT NULL UNIQUE
                    DEFAULT ('BK' || lpad(nextval('account_number_seq')::text, 10, '0')),   -- e.g. BK0010000001
    owner_user_id   UUID          NOT NULL,                -- logical ref -> auth-db.users.user_id
    account_type    VARCHAR(10)   NOT NULL CHECK (account_type IN ('SAVINGS', 'CURRENT')),
    balance         NUMERIC(18,2) NOT NULL DEFAULT 0 CHECK (balance >= 0),   -- initial balance is zero (B2)
    currency        CHAR(3)       NOT NULL DEFAULT 'INR',
    status          VARCHAR(10)   NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'CLOSED')),
    created_at      TIMESTAMPTZ   NOT NULL DEFAULT now()
);
CREATE INDEX ix_accounts_owner ON accounts (owner_user_id);

-- Ledger of applied balance changes. Makes debit/credit/transfer idempotent and
-- gives transaction-service a monotonic ordering key (ledger_seq) for statements.
CREATE TABLE balance_movements (
    movement_seq   BIGSERIAL     PRIMARY KEY,              -- returned to callers as ledger_seq
    reference_id   UUID          NOT NULL,                 -- = transaction_id of the caller's PENDING row
    account_id     UUID          NOT NULL REFERENCES accounts (account_id),
    direction      VARCHAR(6)    NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    amount         NUMERIC(18,2) NOT NULL CHECK (amount > 0),
    balance_after  NUMERIC(18,2) NOT NULL,
    created_at     TIMESTAMPTZ   NOT NULL DEFAULT now(),
    UNIQUE (reference_id, account_id, direction)
);
CREATE INDEX ix_movements_account_seq ON balance_movements (account_id, movement_seq DESC);
```
Atomic debit (single statement, no read-modify-write):
`UPDATE accounts SET balance = balance - :amt WHERE account_id = :id AND status = 'ACTIVE' AND balance >= :amt RETURNING balance;` - zero rows -> `409 INSUFFICIENT_FUNDS` (or 404 if the account does not exist). Transfer: `SELECT ... FOR UPDATE` both rows ordered by `account_id` (deadlock-free), then debit + credit + two `balance_movements` inserts in one DB transaction. Replay: if a movement for `(reference_id, account_id, direction)` already exists, return it with `replayed: true` and change nothing.

## 4. transaction-db - `services/transaction-service/db/init.sql`

```sql
-- One row per client idempotency key (transfers). request_id is UNIQUE: that is the double-debit guard.
CREATE TABLE idempotency_keys (
    request_id      VARCHAR(64)  PRIMARY KEY,              -- client "requestId": 8-64 chars [A-Za-z0-9_-]
    user_id         UUID         NOT NULL,                 -- logical ref -> auth-db.users.user_id
    endpoint        VARCHAR(40)  NOT NULL DEFAULT 'POST /transactions/transfer',
    request_hash    CHAR(64)     NOT NULL,                 -- sha256 of canonical {from_account_id,to_account_number,amount}
    status          VARCHAR(10)  NOT NULL CHECK (status IN ('PENDING', 'COMPLETED')),
    response_status INTEGER,                               -- set when COMPLETED
    response_body   JSONB,                                 -- exact body returned the first time
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE TABLE transactions (
    transaction_id              UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id                  UUID          NOT NULL,    -- logical ref -> account-db.accounts.account_id
    owner_user_id               UUID          NOT NULL,    -- denormalised owner of account_id
    type                        VARCHAR(12)   NOT NULL CHECK (type IN ('DEPOSIT', 'WITHDRAWAL', 'TRANSFER_OUT', 'TRANSFER_IN')),
    amount                      NUMERIC(18,2) NOT NULL CHECK (amount > 0),
    currency                    CHAR(3)       NOT NULL DEFAULT 'INR',
    status                      VARCHAR(10)   NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'COMPLETED')),
    balance_after               NUMERIC(18,2),             -- running balance; NULL until COMPLETED
    ledger_seq                  BIGINT,                    -- account-db movement_seq; NULL until COMPLETED
    request_id                  VARCHAR(64) REFERENCES idempotency_keys (request_id),   -- transfers only
    counterparty_account_id     UUID,
    counterparty_account_number VARCHAR(12),
    description                 VARCHAR(140),
    created_at                  TIMESTAMPTZ   NOT NULL DEFAULT now(),
    completed_at                TIMESTAMPTZ
);
CREATE UNIQUE INDEX ux_transactions_request_type ON transactions (request_id, type) WHERE request_id IS NOT NULL;
CREATE INDEX ix_transactions_statement ON transactions (account_id, ledger_seq DESC) WHERE status = 'COMPLETED';
```
Statement query: `WHERE account_id = :id AND status = 'COMPLETED' AND completed_at >= :from AND completed_at < :to_plus_1_day ORDER BY ledger_seq DESC LIMIT :limit` -> newest first; `running_balance` is the stored `balance_after`. PENDING rows are never shown. A definite failure (409) deletes its PENDING `transactions` rows first, then the PENDING idempotency key, so the same `requestId` can be retried.

## 5. notif-db - `services/notification-service/db/init.sql`

```sql
CREATE TABLE notifications (
    notification_id  UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          UUID         NOT NULL,                -- logical ref -> auth-db.users.user_id (recipient)
    event_id         UUID         NOT NULL,                -- from the RabbitMQ envelope
    type             VARCHAR(20)  NOT NULL CHECK (type IN ('TRANSFER_SENT', 'TRANSFER_RECEIVED', 'LOGIN')),
    message          TEXT         NOT NULL,
    payload          JSONB        NOT NULL DEFAULT '{}'::jsonb,
    correlation_id   VARCHAR(64)  NOT NULL,
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT now(),
    UNIQUE (event_id, user_id)                              -- idempotent consumer
);
CREATE INDEX ix_notifications_user_created ON notifications (user_id, created_at DESC);
```
Consumer behaviour: `transfer.completed` -> two rows (sender `TRANSFER_SENT`, recipient `TRANSFER_RECEIVED`); `user.logged_in` -> one `LOGIN` row. Insert with `ON CONFLICT (event_id, user_id) DO NOTHING`. Message templates are in `02-api-contracts.md` (notifications).

## 6. audit-db - `services/ai-assistant-service/db/init.sql`

```sql
CREATE TABLE ai_audit_log (
    audit_id              BIGSERIAL     PRIMARY KEY,
    created_at            TIMESTAMPTZ   NOT NULL DEFAULT now(),         -- timestamp
    correlation_id        VARCHAR(64)   NOT NULL,
    user_id               UUID          NOT NULL,                       -- logical ref -> auth-db.users.user_id
    user_role             VARCHAR(10)   NOT NULL CHECK (user_role IN ('CUSTOMER', 'ADMIN')),
    endpoint              VARCHAR(30)   NOT NULL CHECK (endpoint IN ('/ai/chat', '/ai/explain-transactions', '/ai/ingest')),
    masked_question       TEXT,                                         -- PII-MASKED text only; NULL for ingest / INPUT_REJECTED
    pii_types             TEXT[]        NOT NULL DEFAULT '{}',          -- e.g. {CARD,EMAIL}; types only, never values
    prompt_template       VARCHAR(40),                                  -- e.g. rag_v2_structured; NULL when no model call
    prompt_version        INTEGER,
    model_deployment      VARCHAR(100),                                 -- chat deployment (ingest: embedding deployment)
    embedding_deployment  VARCHAR(100),
    temperature           NUMERIC(3,2),
    top_p                 NUMERIC(3,2),
    prompt_tokens         INTEGER       NOT NULL DEFAULT 0,             -- from the API response `usage`
    completion_tokens     INTEGER       NOT NULL DEFAULT 0,
    total_tokens          INTEGER       NOT NULL DEFAULT 0,
    embedding_tokens      INTEGER       NOT NULL DEFAULT 0,
    retrieved_sources     JSONB         NOT NULL DEFAULT '[]'::jsonb,   -- [{"document_name","page","chunk_id","score"}] above threshold
    top_score             NUMERIC(5,4),
    guardrail_outcome     VARCHAR(20)   NOT NULL CHECK (guardrail_outcome IN (
                              'PASSED', 'BLOCKED_INJECTION', 'REFUSED_SCOPE', 'REFUSED_ACTION', 'REFUSED_DATA_ACCESS',
                              'NOT_FOUND', 'CONTENT_FILTERED', 'ESCALATED', 'TOOL_DENIED', 'LLM_ERROR', 'INPUT_REJECTED')),
    confidence            NUMERIC(4,3),
    escalated             BOOLEAN       NOT NULL DEFAULT FALSE,
    tools_called          JSONB         NOT NULL DEFAULT '[]'::jsonb,   -- [{"name","account_id","limit","allowed":true|false}]
    http_status           INTEGER       NOT NULL,
    error_code            VARCHAR(40),
    latency_ms            INTEGER       NOT NULL DEFAULT 0
);
CREATE INDEX ix_audit_created      ON ai_audit_log (created_at DESC);
CREATE INDEX ix_audit_user         ON ai_audit_log (user_id, created_at DESC);
CREATE INDEX ix_audit_outcome      ON ai_audit_log (guardrail_outcome);
CREATE INDEX ix_audit_correlation  ON ai_audit_log (correlation_id);
```
**PII-free by construction:** there is no column for the raw question, the answer text, the transaction data returned by the tool, tokens, emails or IPs. Only the masked question, PII *types*, counts, IDs and metadata are stored. Ingestion runs write one row with `endpoint='/ai/ingest'`, `masked_question=NULL`, `embedding_tokens` = total, `guardrail_outcome='PASSED'`.

## 7. Qdrant collection `bank_policy_chunks`

- Created by ai-assistant-service on startup if missing: vector size `AZURE_OPENAI_EMBEDDING_DIMENSIONS` (1536 for text-embedding-3-small), distance `Cosine`. If it exists with a different size, fail startup with a clear error (do not silently recreate).
- **Point ID:** UUIDv5 over `chunk_id` using a fixed namespace constant -> upserting the same chunk twice overwrites instead of duplicating.
- **Payload indexes:** keyword index on `document_name` and on `content_hash`.
- **Payload schema (exactly these 7 fields, no others):**

| Field | Type | Meaning / example |
|---|---|---|
| `document_name` | string (keyword) | blob name: `01-savings-account-terms.txt` |
| `blob_path` | string | `bank-policies/01-savings-account-terms.txt` (container + `/` + blob name) |
| `page` | integer | page where the chunk **starts** (1-based; `.txt`/`.md` use `<<PAGE n>>` markers, PDF real pages, DOCX always 1) |
| `chunk_id` | string | `{document_name}#p{page}-c{index}` where `index` is the chunk's 0-based position within the document, e.g. `01-savings-account-terms.txt#p2-c1` |
| `content_hash` | string (keyword) | lowercase hex SHA-256 of the **blob bytes** (same value on every chunk of the document) |
| `upload_date` | string | blob `last_modified` as ISO-8601 UTC, e.g. `2026-12-04T09:30:00Z` |
| `text` | string | the chunk text that was embedded (page markers removed, whitespace trimmed) |

Example point:
```json
{
  "id": "5d0f8c0e-7c1a-5a52-9b53-2f1d0b1d9a11",
  "vector": [0.012, -0.044, "... 1536 floats ..."],
  "payload": {
    "document_name": "01-savings-account-terms.txt",
    "blob_path": "bank-policies/01-savings-account-terms.txt",
    "page": 1,
    "chunk_id": "01-savings-account-terms.txt#p1-c0",
    "content_hash": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "upload_date": "2026-12-04T09:30:00Z",
    "text": "KESTREL BANK LIMITED SAVINGS ACCOUNT TERMS AND CONDITIONS ..."
  }
}
```
Re-ingestion rules (unchanged / changed / new / removed documents) are in `04-genai-and-guardrails.md` section 2.

## 8. Azure Blob container `bank-policies`

Flat namespace (no folders). Blob name = document name: `^[A-Za-z0-9._-]{1,128}$`. Allowed types: `.pdf .docx .txt .md` (`DOCUMENT_ALLOWED_EXTENSIONS`), max `DOCUMENT_MAX_UPLOAD_MB`. Upload overwrites an existing blob of the same name (that is how a document is "changed"). The container is created by document-service on startup if missing (private access, no anonymous read). The six files in `sample-docs/` are the seed set; `06-fixed-deposit-policy.txt` is uploaded **live** in demo step 13, not before.
