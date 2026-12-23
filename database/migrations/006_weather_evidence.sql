BEGIN;
-- Restrict evidence to the public weather contract. Never grant access to raw tables.
CREATE OR REPLACE FUNCTION observability.weather_fields(payload bytea) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE STRICT SET search_path = pg_catalog AS $$
DECLARE
  source jsonb;
  section text;
  fields jsonb;
  result jsonb := '{}'::jsonb;
BEGIN
  IF octet_length(payload)>65536 THEN RETURN NULL; END IF;
  source := convert_from(payload, 'UTF8')::jsonb;
  IF jsonb_typeof(source) <> 'object' THEN RETURN NULL; END IF;
  IF source ? 'utc_offset_seconds' AND jsonb_typeof(source->'utc_offset_seconds')='number' THEN
    result := jsonb_build_object('utc_offset_seconds',source->'utc_offset_seconds');
  END IF;
  FOREACH section IN ARRAY ARRAY['current','current_units'] LOOP
    IF jsonb_typeof(source->section)='object' THEN
      SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) INTO fields
        FROM jsonb_each(source->section)
        WHERE key IN ('time','temperature_2m','relative_humidity_2m','precipitation','wind_speed_10m')
        AND (jsonb_typeof(value) IN ('number','null','boolean')
          OR (section='current' AND key='time' AND value #>> '{}' ~ '^[0-9T:+.Z-]{10,35}$')
          OR (section='current_units' AND value #>> '{}' IN ('iso8601',U&'\00B0C','%','mm','km/h')));
      result := result || jsonb_build_object(section,fields);
    END IF;
  END LOOP;
  RETURN result;
EXCEPTION WHEN data_exception THEN RETURN NULL;
END $$;
CREATE OR REPLACE VIEW observability.weather_evidence AS
SELECT a.run_id,a.request_id,p.received_at,p.checksum,
       observability.weather_fields(p.body) AS response,
       observability.weather_fields(q.test_body) AS validation_copy
FROM raw.ingestion_attempts a JOIN observability.runs r USING(run_id)
JOIN raw.source_payloads p USING(request_id)
LEFT JOIN LATERAL (
  SELECT test_body FROM raw.quarantine WHERE request_id=a.request_id AND test_body IS NOT NULL
  ORDER BY check_id LIMIT 1
) q ON r.status='failed' AND r.task='validate'
WHERE r.dataset_id='weather' AND a.http_status BETWEEN 200 AND 299;
GRANT SELECT ON observability.weather_evidence TO evidence_reader;
COMMIT;
