"""One scheduled flow per city. The HTTP connector owns bounded retries."""
from prefect import flow, task
from prefect.runtime import flow_run, task_run
from datetime import datetime, timezone
import json
import os

from data_platform.ingestion import capture
from data_platform.pipeline import connect
from data_platform.weather import CITIES, PARAMS, URL, WEATHER, process
from data_platform.telemetry import Timing, record_build

INTERVAL_SECONDS = 300


@task(name="Fetch and preserve response", persist_result=False)
def fetch(city: str, run_id: str):
    lat, lon = CITIES[city]
    def register(db, run):
        record_build(db, run, flow_run.scheduled_start_time,
                     dict(cities=CITIES, params=PARAMS, url=URL,
                          interval=None if os.getenv("PLATFORM_HOST") == "labdb" else INTERVAL_SECONDS),
                     WEATHER.contract)

    with connect() as db, Timing(db, run_id, task_run.id, "fetch") as metric:
        _, ok = capture(db, "weather", city, URL,
                        dict(PARAMS, latitude=lat, longitude=lon), run_id=run_id, on_start=register)
        if not ok:
            raise RuntimeError(f"{city} fetch failed. See request attempts for {run_id}")
        metric.outcome = "saved"


@task(name="Validate, transform and load", persist_result=False)
def validate_load(run_id: str):
    with connect() as db, Timing(db, run_id, task_run.id, "process") as metric:
        outcome = process(db, run_id)
        metric.outcome = outcome
        if outcome == "rejected":
            raise ValueError(f"Quality checks failed for {run_id}. See raw.quarantine")
        body, = db.execute("""SELECT body FROM raw.source_payloads
            JOIN raw.ingestion_attempts USING(request_id) WHERE run_id=%s
            ORDER BY attempt DESC LIMIT 1""", (run_id,)).fetchone()
        stamp = datetime.fromisoformat(json.loads(body)["current"]["time"])
        metric.source_time = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    return outcome


@flow(name="Weather ingestion", flow_run_name="{city}-weather", log_prints=True,
      persist_result=False)
def weather_flow(city: str):
    run_id = str(flow_run.id)
    print(f"Starting {city} | PostgreSQL run_id={run_id}")
    fetch(city, run_id)
    outcome = validate_load(run_id)
    print(f"{city}: {outcome}")
