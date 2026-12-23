\getenv writer_password WRITER_PASSWORD
\getenv reader_password READER_PASSWORD
BEGIN;
REVOKE ALL ON DATABASE platform FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE ROLE pipeline_writer LOGIN PASSWORD :'writer_password';
CREATE ROLE evidence_reader LOGIN PASSWORD :'reader_password';
GRANT CONNECT ON DATABASE platform TO pipeline_writer, evidence_reader;
COMMIT;
