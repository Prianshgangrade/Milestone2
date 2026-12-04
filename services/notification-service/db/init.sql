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
