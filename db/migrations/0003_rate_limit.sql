-- Durable per-key / per-IP rate limiting (fixed window, one row per window).

CREATE TABLE IF NOT EXISTS rate_counters (
    bucket timestamptz NOT NULL,
    key    text        NOT NULL,
    count  int         NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket, key)
);

CREATE INDEX IF NOT EXISTS idx_rate_counters_bucket ON rate_counters (bucket);
