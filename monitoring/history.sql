\getenv history_password HISTORY_WRITER
CREATE ROLE history_writer LOGIN PASSWORD :'history_password';
CREATE TABLE observations (
    run_id text PRIMARY KEY,
    detail jsonb NOT NULL
);
CREATE TABLE incidents (
    incident_id text PRIMARY KEY,
    environment text NOT NULL,
    opened_at timestamptz NOT NULL,
    recovered_at timestamptz,
    status text NOT NULL,
    previous_id text,
    detail jsonb NOT NULL
);
GRANT SELECT, INSERT, UPDATE ON observations, incidents TO history_writer;
