BEGIN;
SET LOCAL ROLE pipeline_writer;
INSERT INTO observability.runs (run_id,dataset_id,partition_key,task,status)
VALUES ('test-' || txid_current(),'sample','local','fetch','running');
SET LOCAL ROLE evidence_reader;
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM observability.run_evidence WHERE run_id = 'test-' || txid_current()) THEN
    RAISE EXCEPTION 'Missing test run';
  END IF;
  BEGIN
    UPDATE observability.runs SET status='failed' WHERE run_id = 'test-' || txid_current();
    RAISE EXCEPTION 'Unexpected write permission';
  EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'PASS: writer inserted, reader selected, reader update denied';
  END;
  BEGIN
    PERFORM 1 FROM raw.source_payloads LIMIT 1;
    RAISE EXCEPTION 'Unexpected raw access';
  EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'PASS: direct raw access denied';
  END;
END $$;
ROLLBACK;
