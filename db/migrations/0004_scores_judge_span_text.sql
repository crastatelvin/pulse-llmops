-- A span id is a text identifier everywhere else in the schema; keep it text here
-- too so judge spans (16-hex ids from OTel) are storable without coercion.

ALTER TABLE scores
    ALTER COLUMN judge_span_id TYPE text
    USING judge_span_id::text;
