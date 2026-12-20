-- PULSE v2 — initial schema
-- Every object is idempotent so the migrator can be re-run safely.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------------------
-- tenancy
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS projects (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name            text NOT NULL,
    slug            text NOT NULL UNIQUE,
    retention_days  int  NOT NULL DEFAULT 30 CHECK (retention_days BETWEEN 1 AND 3650),
    capture_mode    text NOT NULL DEFAULT 'full'  CHECK (capture_mode IN ('none','metadata','full')),
    pii_policy      text NOT NULL DEFAULT 'redact' CHECK (pii_policy IN ('off','redact','hash')),
    budget_usd      numeric(12,4),
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         citext NOT NULL UNIQUE,
    name          text NOT NULL DEFAULT '',
    password_hash text NOT NULL,
    is_active     bool NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz
);

CREATE TABLE IF NOT EXISTS memberships (
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role       text NOT NULL CHECK (role IN ('owner','admin','member','viewer')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, user_id)
);

CREATE TABLE IF NOT EXISTS api_keys (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id   uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name         text NOT NULL,
    prefix       text NOT NULL,
    digest       text NOT NULL,
    scopes       text[] NOT NULL DEFAULT '{read}',
    created_by   uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz,
    expires_at   timestamptz,
    revoked_at   timestamptz
);
CREATE INDEX IF NOT EXISTS idx_api_keys_prefix ON api_keys(prefix);

CREATE TABLE IF NOT EXISTS audit_log (
    id          bigserial PRIMARY KEY,
    project_id  uuid REFERENCES projects(id) ON DELETE CASCADE,
    actor_id    uuid,
    actor_label text NOT NULL DEFAULT '',
    action      text NOT NULL,
    target      text NOT NULL DEFAULT '',
    meta        jsonb NOT NULL DEFAULT '{}'::jsonb,
    ts          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_audit_project_ts ON audit_log(project_id, ts DESC);

-- ---------------------------------------------------------------------------
-- spans (partitioned by day on start_time)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS spans (
    id                uuid        NOT NULL DEFAULT gen_random_uuid(),
    project_id        uuid        NOT NULL,
    trace_id          uuid        NOT NULL,
    span_id           text        NOT NULL,
    parent_span_id    text,
    name              text        NOT NULL DEFAULT 'span',
    kind              text        NOT NULL DEFAULT 'other',
    status            text        NOT NULL DEFAULT 'unset',
    start_time        timestamptz NOT NULL,
    end_time          timestamptz,
    latency_ms        int,
    provider          text,
    model             text,
    operation         text,
    input_tokens      int         NOT NULL DEFAULT 0,
    output_tokens     int         NOT NULL DEFAULT 0,
    cache_read_tokens int         NOT NULL DEFAULT 0,
    cache_write_tokens int        NOT NULL DEFAULT 0,
    cost_usd          numeric(18,8) NOT NULL DEFAULT 0,
    reported_cost_usd numeric(18,8),
    ttft_ms           int,
    user_id           text,
    session_id        text,
    conversation_id   text,
    environment       text,
    release           text,
    input_hash        bytea,
    error_type        text,
    error_message     text,
    attributes        jsonb       NOT NULL DEFAULT '{}'::jsonb,
    ingest_batch      uuid,
    received_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (id, start_time)
) PARTITION BY RANGE (start_time);

CREATE TABLE IF NOT EXISTS spans_default PARTITION OF spans DEFAULT;

CREATE INDEX IF NOT EXISTS idx_spans_project_time ON spans (project_id, start_time DESC);
CREATE INDEX IF NOT EXISTS idx_spans_brin_time    ON spans USING brin (start_time) WITH (pages_per_range = 32);
CREATE INDEX IF NOT EXISTS idx_spans_trace        ON spans (project_id, trace_id);
CREATE INDEX IF NOT EXISTS idx_spans_session      ON spans (project_id, session_id) WHERE session_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_spans_model_time   ON spans (project_id, model, start_time DESC) WHERE model IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_spans_attrs        ON spans USING gin (attributes jsonb_path_ops);
CREATE INDEX IF NOT EXISTS idx_spans_name_trgm    ON spans USING gin (name gin_trgm_ops);
CREATE UNIQUE INDEX IF NOT EXISTS uq_spans_identity
    ON spans (project_id, trace_id, span_id, start_time);

CREATE TABLE IF NOT EXISTS span_payloads (
    project_id  uuid NOT NULL,
    span_id     text NOT NULL,
    start_time  timestamptz NOT NULL,
    input       jsonb,
    output      jsonb,
    tool_args   jsonb,
    tool_result jsonb,
    raw         jsonb,
    redacted    bool NOT NULL DEFAULT false,
    PRIMARY KEY (project_id, span_id, start_time)
);

-- ---------------------------------------------------------------------------
-- traces & sessions (rollups maintained on ingest)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS traces (
    project_id     uuid NOT NULL,
    trace_id       uuid NOT NULL,
    root_name      text NOT NULL DEFAULT 'trace',
    session_id     text,
    user_id        text,
    started_at     timestamptz NOT NULL,
    ended_at       timestamptz,
    span_count     int NOT NULL DEFAULT 0,
    error_count    int NOT NULL DEFAULT 0,
    total_cost_usd numeric(18,8) NOT NULL DEFAULT 0,
    total_tokens   bigint NOT NULL DEFAULT 0,
    max_latency_ms int NOT NULL DEFAULT 0,
    environment    text,
    tags           text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (project_id, trace_id)
);
CREATE INDEX IF NOT EXISTS idx_traces_time ON traces (project_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_traces_session ON traces (project_id, session_id) WHERE session_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS sessions (
    project_id  uuid NOT NULL,
    session_id  text NOT NULL,
    user_id     text,
    started_at  timestamptz NOT NULL,
    ended_at    timestamptz,
    trace_count int NOT NULL DEFAULT 0,
    span_count  int NOT NULL DEFAULT 0,
    cost_usd    numeric(18,8) NOT NULL DEFAULT 0,
    PRIMARY KEY (project_id, session_id)
);
CREATE INDEX IF NOT EXISTS idx_sessions_time ON sessions (project_id, started_at DESC);

-- ---------------------------------------------------------------------------
-- metric rollups
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS metric_rollups_1m (
    project_id  uuid NOT NULL,
    bucket      timestamptz NOT NULL,
    model       text NOT NULL DEFAULT '',
    provider    text NOT NULL DEFAULT '',
    environment text NOT NULL DEFAULT '',
    span_count  int NOT NULL DEFAULT 0,
    error_count int NOT NULL DEFAULT 0,
    p50_ms      numeric(12,2) NOT NULL DEFAULT 0,
    p95_ms      numeric(12,2) NOT NULL DEFAULT 0,
    p99_ms      numeric(12,2) NOT NULL DEFAULT 0,
    input_tokens  bigint NOT NULL DEFAULT 0,
    output_tokens bigint NOT NULL DEFAULT 0,
    cost_usd    numeric(18,8) NOT NULL DEFAULT 0,
    ttft_p95_ms numeric(12,2) NOT NULL DEFAULT 0,
    PRIMARY KEY (project_id, bucket, model, provider, environment)
);
CREATE INDEX IF NOT EXISTS idx_rollups_1m_bucket ON metric_rollups_1m (project_id, bucket DESC);

CREATE TABLE IF NOT EXISTS rollup_state (
    project_id uuid PRIMARY KEY,
    covered_to timestamptz NOT NULL
);

-- ---------------------------------------------------------------------------
-- evaluations
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS evaluators (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        text NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('deterministic','llm_judge','human')),
    config      jsonb NOT NULL DEFAULT '{}'::jsonb,
    sampling_bp int NOT NULL DEFAULT 0 CHECK (sampling_bp BETWEEN 0 AND 10000),
    enabled     bool NOT NULL DEFAULT true,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, name)
);

CREATE TABLE IF NOT EXISTS scores (
    id           bigserial PRIMARY KEY,
    project_id   uuid NOT NULL,
    span_id      text NOT NULL,
    trace_id     uuid,
    evaluator_id uuid REFERENCES evaluators(id) ON DELETE CASCADE,
    value        numeric(8,4) NOT NULL,
    label        text,
    explanation  text,
    source       text NOT NULL DEFAULT 'judge' CHECK (source IN ('api','judge','human')),
    judge_span_id uuid,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_scores_span ON scores (project_id, span_id);
CREATE INDEX IF NOT EXISTS idx_scores_time ON scores (project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS datasets (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        text NOT NULL,
    description text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, name)
);

CREATE TABLE IF NOT EXISTS dataset_items (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_id  uuid NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    input       jsonb NOT NULL,
    expected    jsonb,
    meta        jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS experiments (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id        uuid NOT NULL,
    dataset_id        uuid NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    prompt_version_id uuid,
    model             text NOT NULL DEFAULT '',
    status            text NOT NULL DEFAULT 'running',
    started_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz,
    summary           jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS experiment_items (
    id               bigserial PRIMARY KEY,
    experiment_id    uuid NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    dataset_item_id  uuid NOT NULL,
    output           text,
    scores           jsonb NOT NULL DEFAULT '{}'::jsonb,
    cost_usd         numeric(18,8) NOT NULL DEFAULT 0,
    latency_ms       int,
    error            text
);

-- ---------------------------------------------------------------------------
-- prompts
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prompts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        text NOT NULL,
    description text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, name)
);

CREATE TABLE IF NOT EXISTS prompt_versions (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    prompt_id      uuid NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
    version        int NOT NULL,
    messages       jsonb NOT NULL DEFAULT '[]'::jsonb,
    model_params   jsonb NOT NULL DEFAULT '{}'::jsonb,
    commit_message text NOT NULL DEFAULT '',
    created_by     uuid,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (prompt_id, version)
);

CREATE TABLE IF NOT EXISTS prompt_labels (
    prompt_id  uuid NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
    label      text NOT NULL,
    version_id uuid NOT NULL REFERENCES prompt_versions(id) ON DELETE CASCADE,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (prompt_id, label)
);

CREATE TABLE IF NOT EXISTS prompt_runs (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id        uuid NOT NULL,
    prompt_version_id uuid REFERENCES prompt_versions(id) ON DELETE SET NULL,
    span_id           text,
    dataset_item_id   uuid,
    output            text,
    cost_usd          numeric(18,8) NOT NULL DEFAULT 0,
    created_at        timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- alerting
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS channels (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id   uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind         text NOT NULL CHECK (kind IN ('webhook','slack','in_app')),
    name         text NOT NULL DEFAULT '',
    config       jsonb NOT NULL DEFAULT '{}'::jsonb,
    signing_digest text,
    enabled      bool NOT NULL DEFAULT true,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS alert_rules (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        text NOT NULL,
    metric      text NOT NULL CHECK (metric IN ('p95_latency_ms','error_rate_pct','cost_usd','span_count','ttft_p95_ms')),
    comparator  text NOT NULL CHECK (comparator IN ('gt','gte','lt','lte')),
    threshold   numeric(18,4) NOT NULL,
    window_s    int NOT NULL DEFAULT 300 CHECK (window_s BETWEEN 60 AND 86400),
    group_by    text[] NOT NULL DEFAULT '{}',
    min_count   int NOT NULL DEFAULT 1,
    cooldown_s  int NOT NULL DEFAULT 900,
    severity    text NOT NULL DEFAULT 'warning' CHECK (severity IN ('info','warning','error','critical')),
    enabled     bool NOT NULL DEFAULT true,
    channel_ids uuid[] NOT NULL DEFAULT '{}',
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS alert_events (
    id          bigserial PRIMARY KEY,
    rule_id     uuid NOT NULL REFERENCES alert_rules(id) ON DELETE CASCADE,
    project_id  uuid NOT NULL,
    dedup_key   text NOT NULL,
    state       text NOT NULL CHECK (state IN ('firing','resolved','suppressed')),
    value       numeric(18,4) NOT NULL DEFAULT 0,
    threshold   numeric(18,4) NOT NULL DEFAULT 0,
    first_seen  timestamptz NOT NULL DEFAULT now(),
    last_seen   timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    notified_at timestamptz,
    meta        jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_alert_events_open ON alert_events (project_id, state, last_seen DESC);
CREATE INDEX IF NOT EXISTS idx_alert_events_dedup ON alert_events (rule_id, dedup_key, state);

CREATE TABLE IF NOT EXISTS silences (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL,
    rule_id    uuid REFERENCES alert_rules(id) ON DELETE CASCADE,
    starts_at  timestamptz NOT NULL DEFAULT now(),
    ends_at    timestamptz NOT NULL,
    reason     text NOT NULL DEFAULT '',
    created_by uuid
);

-- ---------------------------------------------------------------------------
-- search & jobs
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS span_embeddings (
    project_id uuid NOT NULL,
    span_id    text NOT NULL,
    model      text NOT NULL,
    embedding  vector(768) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, span_id)
);
CREATE INDEX IF NOT EXISTS idx_span_embeddings_hnsw
    ON span_embeddings USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);

CREATE TABLE IF NOT EXISTS job_queue (
    id           bigserial PRIMARY KEY,
    kind         text NOT NULL,
    payload      jsonb NOT NULL DEFAULT '{}'::jsonb,
    run_at       timestamptz NOT NULL DEFAULT now(),
    attempts     int NOT NULL DEFAULT 0,
    max_attempts int NOT NULL DEFAULT 5,
    locked_by    text,
    locked_at    timestamptz,
    state        text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','running','done','failed')),
    last_error   text,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_job_queue_ready ON job_queue (state, run_at);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version    text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);
