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
