# Person 1 · Local database

Start Docker Desktop. From the repository root in PowerShell run

```powershell
.\data_platform\setup.ps1
docker compose -f data_platform/compose.yaml ps
```

The script generates three local passwords once in data_platform/.env, starts PostgreSQL 16, checks both logins and runs tests/platform/permissions.sql inside a transaction that rolls back. Expect two PASS notices and a healthy container. No Python packages are required for this stage.

Connect to platform at 127.0.0.1 port 55432. Use pipeline_writer with PLATFORM_WRITER for ingestion. The evidence_reader account uses PLATFORM_READER for restricted evidence views, including selected weather fields. Keep the postgres admin password private. Do not share .env or commit it. If your project folder syncs to OneDrive, the local file may sync too.

The raw schema stores request attempts and original bytes, processed stores normalized records, and observability tracks runs. The initialization scripts run only on an empty volume. Keep .env with that volume. Editing credentials or SQL files alone will not change an existing database.

To stop the service while preserving data run

```powershell
docker compose -f data_platform/compose.yaml stop
```

Run setup.ps1 again to resume. If Docker is not found, reopen PowerShell after installing Docker Desktop. For startup errors check Docker Desktop and the availability of port 55432.

## Task 2 — Chennai raw ingestion

Run these commands from the repository root with PostgreSQL running. For a new checkout only, prepare the local Python environment first.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r data_platform/requirements.txt
```

Fetch a new reading from Open-Meteo and verify the stored response.

```powershell
.\.venv\Scripts\python.exe -m data_platform.weather
```

Read the last successful Chennai response without calling the API or inserting a run.

```powershell
.\.venv\Scripts\python.exe -m data_platform.weather --latest
```

The preview uses the local pipeline account with read-only transactions. The agent reader stays restricted to metadata. Each fetch records a run, up to three HTTP attempts and any returned bodies. Success here means a nonempty HTTP 2xx response. A SHA-256 match confirms storage integrity. Field validation, normalized readings and scheduling are separate milestones. Source times use UTC. Weather data provided by [Open-Meteo](https://open-meteo.com/).

## Optional local pgAdmin

After setup, run `.\data_platform\browse.ps1` from the repository root. Allow a minute for initialization. Visit http://127.0.0.1:5050 and sign in with viewer@example.com and the PGADMIN_LOGIN value in data_platform/.env. Keep this file private. The login is initialized on first startup and persisted in the pgadmin_data volume.

Expand Servers > Hackathon Platform > Databases > platform > Schemas > raw > Views. Right-click weather_preview and choose View/Edit Data > All Rows. This separate local viewer can read raw data. Never give it to the investigation agent. The database port stays at 55432 on the host, while containers use postgres:5432.

Stop the optional UI with `docker compose -f data_platform/compose.yaml stop pgadmin`. The team can run the pipeline without pgAdmin.

## Task 3 — Validate and load

Run setup.ps1 again for an existing database to apply 002_quality.sql. Refresh the virtual environment with the requirements command above. New weather fetches now validate and load automatically. The HTTP success description in Task 2 applies only to the capture stage. The latest preview remains read-only.

From the repository root, process earlier successful fetches once and run the offline contract tests.

```powershell
.\.venv\Scripts\python.exe -m data_platform.weather --backfill
.\.venv\Scripts\python.exe -m unittest discover -s tests/platform -v
```

The UTC weather contract accepts Celsius, percent, mm and km/h. It rejects observations older than 30 minutes or over 5 minutes ahead of the original receipt time. It maps fields to processed.weather_readings. Repeating a city and source timestamp adds no duplicate. A newer response can correct measurements. Raw bytes remain in raw.source_payloads.

To demonstrate a duplicate and a missing field after at least one valid load, run the following against the local demo database only.

```powershell
.\.venv\Scripts\python.exe -m tests.platform.quality_demo
```

Each demo adds two validation events and one marked quarantine entry. The modified copy cannot update processed data. Inspect observability.quality_checks, raw.quarantine and processed.weather_readings in pgAdmin. The evidence_reader role can access observability.quality_evidence without raw bodies.

## Task 4 — Multiple cities and reusable HTTP JSON ingestion

Run setup.ps1 to install the summary views on an existing database. From the repository root use these PowerShell commands.

```powershell
.\.venv\Scripts\python.exe -m data_platform.weather --all
.\.venv\Scripts\python.exe -m data_platform.weather --latest --all
.\.venv\Scripts\python.exe -m data_platform.weather --city Mumbai
.\.venv\Scripts\python.exe -m tests.platform.check_pipeline -v
```

The first command runs once for every entry in datasets/cities.json. The second reads saved data only. Each city has its own run and failure result. In pgAdmin refresh processed > Views and open weather_hourly or weather_daily. UTC buckets show sample means over unique stored observations, including partial periods. They are not full-day forecasts.

To add another single-object JSON GET API, define a Pydantic model, a loader returning the number of changed rows, and a Dataset with a stable name. Call run_http(db, dataset, partition, url, params) from a trusted source-specific entry point. See datasets/orders.py for an example where order_id is globally unique. The loader owns deduplication and correction rules. Use a new definition for a different schema. Keep credentials out of logs and never accept URLs directly from incident text.

The integration test requires one saved reading. It simulates an orders API and verifies valid, duplicate and incomplete responses in PostgreSQL, then checks known temperature averages. All test rows roll back. CSV, streaming, authentication, pagination and schema discovery are outside this connector.

## Task 5 — Scheduled weather runs

After setup.ps1, start or resume from the repo root. Repeat after changing the Python code to rebuild the runner.

```powershell
.\data_platform\start-schedule.ps1
```

Open [Prefect](http://127.0.0.1:4200). Deployments lists five cities. Each deployment saves the city parameter and a 300-second schedule for the same Weather ingestion flow. The runner handles two cities at a time and one run per city. Allow several minutes for the first cycle.

Open a flow run and inspect the tasks and logs.

1. Fetch and preserve response calls Open-Meteo and stores original bytes. Up to three HTTP attempts happen inside this task. Check the logs and raw.ingestion_attempts for retries.
2. Validate, transform and load checks the saved response. A rejection is quarantined and fails the task. A repeated observation can complete with unchanged data. SQL views calculate summaries when queried.

Match the run UUID in the log to observability.runs.run_id in [pgAdmin](http://127.0.0.1:5050). Prefect stores orchestration history on its own Docker volume. PostgreSQL stores weather and request history. Manual Python commands bypass Prefect.

Stop automated requests while keeping PostgreSQL and pgAdmin running with these commands.

```powershell
docker compose -f data_platform/compose.yaml --profile schedule stop runner
docker compose -f data_platform/compose.yaml --profile schedule stop prefect
```

Keep the laptop awake with internet and Docker running. Keep the unauthenticated dashboard local. The schedule makes about 1,440 requests per full day before retries. Automated incident investigation belongs to the monitoring and agent modules.

## Task 6 — Trace scheduled runs

Run setup.ps1 to apply 004_telemetry.sql. Rebuild using start-schedule.ps1 to capture Git metadata. Existing runs are not backfilled. Use pgAdmin > platform > Schemas > observability > Views > metrics.

```sql
SELECT partition_key, run_id, stage, duration_ms, retries, outcome,
       changed_rows, source_age_seconds, git_state, left(build_id,12) AS build
FROM observability.metrics
ORDER BY started_at DESC, stage
LIMIT 20;
```

Each Prefect run normally produces a fetch and a process row. A fetch failure can have just one. Task durations measure the Python operation, excluding Prefect queue time. HTTP duration sums request attempts. Source age is seconds between observation and receipt, not time since the latest pipeline execution. An accepted repeat can have zero changed rows. If PostgreSQL is unavailable use Prefect logs. A missing metric is not proof of a successful task.

The reader can SELECT the metrics view. The local viewer can also inspect observability.builds for public configuration snapshots. The runner hashes its packaged Python, JSON and requirements files. The schema fingerprint covers the Pydantic JSON schema. Configuration changes and validation code changes can be distinguished using the separate hashes.

A dirty build has uncommitted files under data_platform or database. Its git_head is context only. deployed_sha stays null unless the build script found a clean checkout. base_sha comes from the previous successful load for that dataset and partition and may be null. A direct Compose build without the script has unknown Git provenance. Never infer an exact Git diff from an unverified build.

## Task 7 — Reproduce two incidents in isolation

From the repository root with Docker running, the local database up, and at least one validated reading, run

```powershell
.\.venv\Scripts\python.exe -m tests.platform.fault_lab
```

This reads the latest accepted payload in a read-only session. A separate disposable PostgreSQL instance replays that successful HTTP response with its original receipt time. The lab exercises the same validation and SQL loader used by the platform, without registering any incidents in live Prefect.

The baseline must load. A temporary column rename must cause PostgreSQL error 42703. A modified validation copy must be rejected and quarantined. Both cases preserve original bytes and the existing reading. A fresh insert must succeed after restoration. The test container stops automatically.

Open tests/platform/private/report.md for the operator's comparison and output/fault_lab/<run-id>/ for per-run evidence. Keep the harness and private report outside the agent's file and Git tools. Share only selected per-run evidence. This is a replay, not a new HTTP measurement or an end-to-end agent diagnosis.

## Task 7B — On-demand Weather Lab in Prefect

Keep the scheduled stack running. From the repository root, run these once after updating the code.

```powershell
.\data_platform\setup.ps1
.\tests\platform\start-lab.ps1
```

The lab uses a dedicated PostgreSQL container named labdb with a persistent labdata volume and separate credentials. It shares only the local Prefect control plane with the normal flows. There is no additional five-minute schedule. Start the four-case rehearsal with

```powershell
.\tests\platform\run-lab.ps1 -Case all
```

Use healthy, schema or quality instead of all to run one case. Each flow fetches fresh Chennai weather and preserves the original bytes. The operator script temporarily renames the humidity column or stages a separate JSON copy without humidity. The pipeline writer cannot change the schema. Red runs are expected for these two cases. The operator restores the lab after each attempt. If PowerShell is interrupted, run the same command with -Case restore before starting another experiment.

In Prefect, filter flow runs by Weather Lab. Compare the task logs with observability.lab_results and observability.schema_history in the lab database. For pgAdmin, register an additional server named Weather Lab with host labdb, port 5432, maintenance database platform, username evidence_reader and the LAB_READER value from the local data_platform/.env file. The existing server continues to show the normal pipeline.

Schema tracking starts at installation in each database. It records the initial processed.weather_readings columns and constraints and later changed snapshots on CREATE TABLE or ALTER TABLE. It does not reconstruct earlier changes or track arbitrary tables. Version IDs are local to each database. Compare the column names at the same position and check the version recorded for the failed run.

Keep the controller, lab setup SQL and admin credentials away from the investigator. The lab runner only receives database writer access. The test operator restores the environment. No diagnosis or remediation is performed by these scripts.

## Level 2 / Task 1B - deployment history

From PowerShell at the repository root with Docker Desktop running and a GitHub origin:

~~~powershell
.\data_platform\start.ps1 -Browse -Lab
.\tests\platform\run-lab.ps1 -Case healthy
.\Check-Deployments.ps1
~~~

The start script rebuilds both runners. Each build registers a fresh deployment UUID and Docker image ID in its own database. The image carries its UUID and Git metadata. Registration time records when the image became available. A run's start time is evidence of actual use. Restarting the same image retains its ID. A Git push, pull or checkout does not deploy anything.

For an existing deployment run only the last command. Add -EnvironmentName live or -EnvironmentName lab to check one service. Wait a five-minute interval after startup for all five cities. The checker compares the active scheduled container or the lab image with the latest recorded runs for that image. A match proves identity, not pipeline health. Use Check-Demo.ps1 for health.

In pgAdmin connect to platform on postgres (live) or labdb (lab) and use Query Tool:

~~~sql
SELECT started_at, environment, repository, partition_key, status, run_id,
       deployment_id, registered_at, image_id, deployed_sha, baseline_run_id, base_sha, comparison
FROM observability.deployment_history
ORDER BY started_at DESC LIMIT 15;
~~~

| Comparison | Meaning |
|---|---|
| untracked | Older run or missing registration. Never infer a deployment from the latest Git commit. |
| unverified_build | Registered image with uncertain source. Its build_head is context only. |
| no_verified_baseline | No verified previous successful load for the same repository, environment, dataset and partition. |
| same_revision | The previous successful load and this run used the same Git revision. |
| revision_changed | Different revisions warrant inspection. This alone is not evidence that a change caused a failure. |

A missing or mismatched image registration leaves deployment_id and deployed_sha empty. Previous runs are never backfilled. Rollback-only regression check after a clean lab build:

~~~powershell
Get-Content -Raw tests/platform/check_deployments.py | docker compose -f data_platform/compose.yaml --profile lab run --rm -T --no-deps labrunner python -
~~~
