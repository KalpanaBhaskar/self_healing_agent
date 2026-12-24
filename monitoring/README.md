# Independent detector

Run the detector as a separate process from the Prefect worker:

```powershell
python -m pip install -r monitoring/requirements.txt
python -m monitoring.detector
```

It polls `PREFECT_API_URL` (default `http://prefect:4200/api`) and reads
`observability.metrics` plus the safe `observability.quality_evidence` view of
the quality checks using the read-only `evidence_reader` account. Configure
`PLATFORM_HOST` (default Docker service `postgres`), `PLATFORM_PORT` (default
`5432`), `PLATFORM_READER`, and optionally `PLATFORM_READER_USER` (default
`evidence_reader`). Keep the detector on a Docker network shared with the
`postgres` and `prefect` services. `PREFECT_API_KEY` is optional for a local
Prefect server.

The polling loop isolates Prefect and PostgreSQL errors. A worker failure does
not stop it; scheduled runs, old successful runs, and database metrics continue
to be checked while the detector process and at least one evidence source are
available.

Alerts are written as `alert.json` beneath `ALERT_DIR` (default
`output/alerts/`). Each alert contains only `alert_id`, `run_id`, `task`,
`city`, `signal`, and UTC `timestamp`. A SQLite ledger at
`ALERT_DEDUPE_DB` (default `output/.monitoring-dedupe.sqlite3`) preserves
deduplication across restarts by `(run_id, task, signal)`.

Polling defaults are configurable with `DETECTOR_POLL_SECONDS`,
`MISSED_RUN_GRACE_SECONDS`, `RUN_INTERVAL_SECONDS`, `STALE_RUN_MULTIPLIER`,
`SOURCE_STALE_SECONDS`, and a comma-separated `EXPECTED_CITIES`. No cause or
fix is inferred or added to an alert.
