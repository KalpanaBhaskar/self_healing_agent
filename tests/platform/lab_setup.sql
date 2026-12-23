BEGIN;
CREATE TABLE IF NOT EXISTS raw.validation_inputs (
  request_id text PRIMARY KEY REFERENCES raw.source_payloads,
  body bytea NOT NULL
);
GRANT SELECT ON raw.validation_inputs TO pipeline_writer;
CREATE TABLE IF NOT EXISTS observability.lab_events (
  run_id text PRIMARY KEY REFERENCES observability.runs,
  schema_version bigint REFERENCES observability.schema_history,
  recorded_at timestamptz DEFAULT clock_timestamp(),
  sqlstate text,
  message text
);
GRANT INSERT ON observability.lab_events TO pipeline_writer;
GRANT SELECT ON observability.lab_events TO evidence_reader;
CREATE OR REPLACE FUNCTION raw.prepare_copy() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
  INSERT INTO raw.validation_inputs VALUES
    (NEW.request_id,convert_to((convert_from(NEW.body,'UTF8')::jsonb
      #- '{current,relative_humidity_2m}')::text,'UTF8'));
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION raw.prepare_copy() FROM PUBLIC;
CREATE OR REPLACE VIEW observability.lab_results AS
SELECT r.started_at,r.run_id,r.partition_key AS city,r.status,r.task,
       e.schema_version,e.sqlstate,e.message,q.errors,q.test_copy
FROM observability.runs r LEFT JOIN observability.lab_events e USING(run_id)
LEFT JOIN observability.quality_evidence q USING(run_id);
GRANT SELECT ON observability.lab_results TO evidence_reader;
COMMIT;
