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
