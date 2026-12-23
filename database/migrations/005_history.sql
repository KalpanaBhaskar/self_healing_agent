BEGIN;
CREATE TABLE IF NOT EXISTS observability.schema_history (
  version_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  relation_name text NOT NULL,
  columns_json jsonb NOT NULL,
  constraints_json jsonb NOT NULL
);
CREATE OR REPLACE FUNCTION observability.snapshot_readings() RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
  target oid := to_regclass('processed.weather_readings');
  cols jsonb;
  rules jsonb;
BEGIN
  IF target IS NULL THEN RETURN; END IF;
  SELECT jsonb_agg(jsonb_build_object('position',attnum,'name',attname,
    'type',format_type(atttypid,atttypmod),'required',attnotnull) ORDER BY attnum)
    INTO cols FROM pg_attribute WHERE attrelid=target AND attnum>0 AND NOT attisdropped;
  SELECT coalesce(jsonb_agg(pg_get_constraintdef(oid) ORDER BY conname),'[]'::jsonb)
    INTO rules FROM pg_constraint WHERE conrelid=target;
  IF NOT EXISTS (SELECT FROM (SELECT * FROM observability.schema_history
       WHERE relation_name='processed.weather_readings' ORDER BY version_id DESC LIMIT 1) h
       WHERE h.columns_json=cols AND h.constraints_json=rules) THEN
    INSERT INTO observability.schema_history(relation_name,columns_json,constraints_json)
      VALUES ('processed.weather_readings',cols,rules);
  END IF;
END $$;
REVOKE ALL ON FUNCTION observability.snapshot_readings() FROM PUBLIC;
SELECT observability.snapshot_readings();
CREATE OR REPLACE FUNCTION observability.after_table_change() RETURNS event_trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
  IF EXISTS (SELECT FROM pg_event_trigger_ddl_commands()
             WHERE objid=to_regclass('processed.weather_readings')) THEN
    PERFORM observability.snapshot_readings();
  END IF;
END $$;
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_event_trigger WHERE evtname='platform_readings_history') THEN
    CREATE EVENT TRIGGER platform_readings_history ON ddl_command_end
      WHEN TAG IN ('CREATE TABLE','ALTER TABLE')
      EXECUTE FUNCTION observability.after_table_change();
  END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname='platform_viewer') THEN
    GRANT SELECT ON observability.schema_history TO platform_viewer;
  END IF;
END $$;
GRANT SELECT ON observability.schema_history TO evidence_reader,pipeline_writer;
COMMIT;
