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
