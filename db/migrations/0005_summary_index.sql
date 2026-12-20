-- The summary endpoint aggregates one time window with a covering scan.
-- Without INCLUDE, Postgres visits the heap for every row to fetch latency_ms,
-- cost and tokens; with it, the whole aggregate is answered from the index.

CREATE INDEX IF NOT EXISTS idx_spans_window_covering
    ON spans (project_id, start_time)
    INCLUDE (latency_ms, cost_usd, input_tokens, output_tokens, status, ttft_ms, model, provider);
