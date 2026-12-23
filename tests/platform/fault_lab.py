"""Run controlled incidents against a disposable PostgreSQL container only."""
import hashlib
import json
import os
import secrets
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg

from data_platform.weather import connect, process

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "postgres:16-alpine@sha256:e7642ac3e515e24afb33f63eb6a21f3326e4c0ae6110129f5ef206ee48502c93"


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, text=True,
                          stdout=subprocess.PIPE, **kwargs).stdout.strip()


@contextmanager
def lab():
    env = dict(os.environ, POSTGRES_PASSWORD=secrets.token_hex(24),
               WRITER_PASSWORD=secrets.token_hex(24), READER_PASSWORD=secrets.token_hex(24))
    cid = docker("run", "--rm", "-d", "--tmpfs", "/var/lib/postgresql/data",
                 "-p", "127.0.0.1::5432", "-e", "POSTGRES_DB=platform",
                 "-e", "POSTGRES_PASSWORD", "-e", "WRITER_PASSWORD", "-e", "READER_PASSWORD",
                 IMAGE, env=env)
    try:
        port = int(docker("port", cid, "5432/tcp").split(":")[-1])
        for _ in range(45):
            try:
                docker("exec", cid, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "platform")
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            raise RuntimeError("Test PostgreSQL did not start")
        sql = ROOT / "database"
        files = [sql / "roles.sql", *sorted((sql / "migrations").glob("*.sql"))]
        docker("exec", "-i", cid, "psql", "-U", "postgres", "-d", "platform",
               "-v", "ON_ERROR_STOP=1", input="\n".join(p.read_text(encoding="utf8") for p in files))
        opts = dict(host="127.0.0.1", port=port, dbname="platform", autocommit=True)
        with psycopg.connect(**opts, user="postgres", password=env["POSTGRES_PASSWORD"]) as owner, \
             psycopg.connect(**opts, user="pipeline_writer", password=env["WRITER_PASSWORD"]) as db:
            yield owner, db
    finally:
        docker("stop", "-t", "5", cid)


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def source():
    with connect() as db:
        db.execute("SET default_transaction_read_only=on")
        row = db.execute("""SELECT w.city,w.request_id,p.received_at,p.body,p.checksum
            FROM processed.weather_readings w JOIN raw.source_payloads p USING(request_id)
            ORDER BY w.loaded_at DESC LIMIT 1""").fetchone()
    require(row and hashlib.sha256(row[3]).hexdigest() == row[4], "Need a verified source reading")
    return row


def snapshot(db):
    return db.execute("""SELECT column_name FROM information_schema.columns
        WHERE table_schema='processed' AND table_name='weather_readings'
        ORDER BY ordinal_position""").fetchall()


def exercise(owner, db, original, scenario):
    city, origin, received, body, checksum = original
    run, req = str(uuid4()), str(uuid4())
    folder = ROOT / "output" / "fault_lab" / run
    folder.mkdir(parents=True)
    # Replays retain original receipt time. No new HTTP response is claimed.
    db.execute("""INSERT INTO observability.runs (run_id,dataset_id,partition_key,task,status)
                  VALUES (%s,'weather',%s,'fetch','running')""", (run, city))
    db.execute("""INSERT INTO raw.ingestion_attempts (request_id,run_id,attempt,http_status)
                  VALUES (%s,%s,1,200)""", (req, run))
    db.execute("""INSERT INTO raw.source_payloads (request_id,received_at,content_type,body,checksum)
                  VALUES (%s,%s,'application/json',%s,%s)""", (req, received, body, checksum))
    before = snapshot(db)
    baseline = db.execute("SELECT * FROM processed.weather_readings").fetchall()
    details = dict(run_id=run, city=city, replay=True, original_request_id=origin,
                   original_received_at=received, checksum=checksum, columns_before=before)
    if scenario == "schema":
        owner.execute("ALTER TABLE processed.weather_readings RENAME COLUMN humidity_pct TO humidity_percent")
    try:
        details["columns_at_run"] = snapshot(db)
        if scenario == "quality":
            modified = json.loads(body)
            del modified["current"]["relative_humidity_2m"]
            copy = json.dumps(modified).encode()
            result = process(db, run, test_body=copy)
            # Test-copy mode leaves live run status alone. This lab owns a dedicated replay run.
            require(result == "rejected", "Invalid copy passed validation")
            db.execute("""UPDATE observability.runs SET status='failed',task='validate',
                          finished_at=now() WHERE run_id=%s""", (run,))
            reason, saved = db.execute("SELECT reason,test_body FROM raw.quarantine WHERE request_id=%s",
                                       (req,)).fetchone()
            require(saved == copy and reason == [{"field":"current.relative_humidity_2m","rule":"missing"}],
                    "Incorrect quarantine record")
            details["validation_errors"] = reason
            (folder / "validation_input.json").write_bytes(saved)
        elif scenario == "schema":
            try:
                process(db, run)
            except psycopg.errors.UndefinedColumn as exc:
                details.update(sqlstate=exc.sqlstate, message=exc.diag.message_primary)
            else:
                raise AssertionError("Expected PostgreSQL undefined column")
        else:
            require(process(db, run) == "loaded", "Healthy load did not insert")
    finally:
        if scenario == "schema":
            owner.execute("ALTER TABLE processed.weather_readings RENAME COLUMN humidity_percent TO humidity_pct")
    require(snapshot(db) == before, "Schema was not restored")
    after = db.execute("SELECT * FROM processed.weather_readings").fetchall()
    intact = db.execute("SELECT body FROM raw.source_payloads WHERE request_id=%s", (req,)).fetchone()[0]
    require(intact == body, "Original response changed")
    status, task, finished = db.execute("""SELECT status,task,finished_at FROM observability.runs
                                          WHERE run_id=%s""", (run,)).fetchone()
    if scenario in ("schema", "quality"):
        require(status == "failed" and baseline == after, "Failure changed processed data")
    else:
        require(status == "success" and len(after) == 1, "Healthy reading missing")
    details.update(status=status, task=task, finished_at=finished, rows_before=len(baseline),
                   rows_after=len(after), original_verified=True, schema_restored=True)
    (folder / "raw.json").write_bytes(intact)
    (folder / "evidence.json").write_text(json.dumps(details, default=str, indent=2), encoding="utf8")
    return details


def main():
    original = source()
    report = ["# Controlled incident replay", "",
              f"Source: {original[0]}, received {original[2]}. Local PostgreSQL replay, no new API call.",
              "", "| Case | Actual run status | Evidence |", "|---|---|---|"]
    with lab() as (owner, db):
        for case in ("baseline", "schema", "quality", "recovery"):
            if case == "recovery":
                # Require a fresh insert after both failures, rather than a duplicate no-op.
                owner.execute("TRUNCATE processed.weather_readings")
            data = exercise(owner, db, original, case)
            rid = data["run_id"]
            report.append(f"| {case} | {data['status']} | [Inspect evidence](../../../output/fault_lab/{rid}/evidence.json) |")
            print(case, data["status"], data.get("message", data.get("validation_errors", "")))
    report.extend(["", "All checks passed. The original response and baseline reading survived both "
                   "failures. The schema was restored and a fresh insert succeeded. "
                   "The disposable database has been removed."])
    private = ROOT / "tests/platform/private"
    private.mkdir(exist_ok=True)
    (private / "report.md").write_text("\n".join(report), encoding="utf8")


if __name__ == "__main__":
    main()
