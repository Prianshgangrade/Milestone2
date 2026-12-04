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
