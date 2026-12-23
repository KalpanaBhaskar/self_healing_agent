"""On-demand Prefect flow. No DDL or fault controls in the runner."""
import os

import psycopg
from prefect import flow, task
from prefect.runtime import flow_run, task_run

from data_platform.flow import fetch
from data_platform.pipeline import connect
from data_platform.telemetry import Timing
from data_platform.weather import process


@task(name="Check and load lab reading", persist_result=False)
def lab_load(run):
    with connect() as db, Timing(db, run, task_run.id, "process") as metric:
        version, = db.execute("SELECT max(version_id) FROM observability.schema_history").fetchone()
        print(f"Table schema version {version}")
        staged = db.execute("""SELECT v.body FROM raw.validation_inputs v
            JOIN raw.ingestion_attempts a USING(request_id) WHERE run_id=%s
            ORDER BY attempt DESC LIMIT 1""", (run,)).fetchone()
        try:
            result = process(db, run, test_body=staged[0] if staged else None)
        except psycopg.Error as exc:
            db.execute("""INSERT INTO observability.lab_events(run_id,schema_version,sqlstate,message)
                          VALUES (%s,%s,%s,%s)""",
                       (run, version, exc.sqlstate, exc.diag.message_primary))
            raise
        metric.outcome = result
        db.execute("INSERT INTO observability.lab_events(run_id,schema_version) VALUES (%s,%s)",
                   (run, version))
        if staged:
            db.execute("""UPDATE observability.runs SET status=%s,task='validate',finished_at=now()
                          WHERE run_id=%s""", ("failed" if result == "rejected" else "success", run))
        if result == "rejected":
            raise ValueError(f"Input rejected. Inspect quality checks for {run}")


@flow(name="Weather Lab", flow_run_name="Lab-{city}", log_prints=True, persist_result=False)
def lab(city="Chennai"):
    if os.getenv("PLATFORM_HOST") != "labdb":
        raise RuntimeError("This flow requires the separate lab database")
    run = str(flow_run.id)
    print(f"Lab run {run}")
    fetch(city, run)
    lab_load(run)


if __name__ == "__main__":
    lab()
