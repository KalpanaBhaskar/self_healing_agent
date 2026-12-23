BEGIN;
CREATE TABLE IF NOT EXISTS observability.quality_checks (
    check_id uuid PRIMARY KEY,
    request_id text NOT NULL REFERENCES raw.source_payloads,
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    test_copy boolean NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('passed','rejected')),
    errors jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS raw.quarantine (
    check_id uuid PRIMARY KEY REFERENCES observability.quality_checks,
    request_id text NOT NULL REFERENCES raw.source_payloads,
    reason jsonb NOT NULL,
    test_body bytea
);
CREATE TABLE IF NOT EXISTS processed.weather_readings (
    city text NOT NULL,
    source_time timestamptz NOT NULL,
    temperature_c double precision NOT NULL,
    humidity_pct double precision NOT NULL CHECK (humidity_pct BETWEEN 0 AND 100),
    precipitation_mm double precision NOT NULL CHECK (precipitation_mm >= 0),
    wind_speed_kmh double precision NOT NULL CHECK (wind_speed_kmh >= 0),
    request_id text NOT NULL REFERENCES raw.source_payloads,
    received_at timestamptz NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (city,source_time)
);
GRANT SELECT, INSERT ON observability.quality_checks, raw.quarantine TO pipeline_writer;
GRANT SELECT, INSERT, UPDATE ON processed.weather_readings TO pipeline_writer;
CREATE OR REPLACE VIEW observability.quality_evidence AS
SELECT a.run_id, q.* FROM observability.quality_checks q
JOIN raw.ingestion_attempts a USING(request_id);
GRANT SELECT ON observability.quality_evidence TO evidence_reader;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname='platform_viewer') THEN
        GRANT SELECT ON observability.quality_checks, observability.quality_evidence,
            raw.quarantine, processed.weather_readings TO platform_viewer;
    END IF;
END $$;
COMMIT;
