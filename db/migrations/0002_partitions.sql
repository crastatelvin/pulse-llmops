-- Partition maintenance: pre-create daily partitions of `spans`.
-- Idempotent; safe to call from the worker every hour.

CREATE OR REPLACE FUNCTION pulse_ensure_partitions(p_back int DEFAULT 7, p_forward int DEFAULT 3)
RETURNS int
LANGUAGE plpgsql
AS $$
DECLARE
    d      date;
    lo     timestamptz;
    hi     timestamptz;
    part   text;
    made   int := 0;
BEGIN
    FOR d IN
        SELECT generate_series(
                   (current_date - p_back),
                   (current_date + p_forward),
                   interval '1 day'
               )::date
    LOOP
        part := format('spans_%s', to_char(d, 'YYYYMMDD'));
        IF NOT EXISTS (
            SELECT 1 FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relname = part AND n.nspname = current_schema()
        ) THEN
            lo := (d::text || ' 00:00:00+00')::timestamptz;
            hi := ((d + 1)::text || ' 00:00:00+00')::timestamptz;
            EXECUTE format(
                'CREATE TABLE %I PARTITION OF spans FOR VALUES FROM (%L) TO (%L)',
                part, lo, hi
            );
            made := made + 1;
        END IF;
    END LOOP;
    RETURN made;
END;
$$;

SELECT pulse_ensure_partitions(14, 7);
