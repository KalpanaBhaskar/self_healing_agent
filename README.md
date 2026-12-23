# SHAASTRA 2027 | Self-healing data platform

**Branch status — Person 1, Tasks 1–8.** This branch runs a weather pipeline, creates controlled incidents in an isolated lab, and exports evidence for investigation. The starter incident agent runs separately. A failed Prefect run does **not** yet trigger an AI investigation.

**Start here:** [Run the platform](#run-the-platform) · [See a failure](#see-a-failure) · [Export evidence](#export-evidence) · [Team handoff](#team-handoff) · [Detailed operations](data_platform/README.md)

## How the pieces fit

```mermaid
flowchart TD
    S[Prefect schedule] --> R[Runner: one flow per city]
    R --> A[Open-Meteo HTTP API]
    A --> B[PostgreSQL: original response and request history]
    B --> V[Validate and transform]
    V -->|valid| W[Unique weather readings]
    W --> H[Hourly and daily SQL views]
    V -->|invalid| Q[Quality checks and quarantine]
    L[On-demand Weather Lab] --> D[Separate lab PostgreSQL]
    R --> F[Prefect run states and logs]
    L --> F
    B --> E[Operator exports evidence]
    D --> E
    F --> E
    E --> C[Starter CLI: JSON, HTML and trace]
    F -. planned .-> M[Monitoring and MCP tools]
    M -. planned .-> I[AI investigation and reviewer dashboard]
```

**Prefect is the scheduler and execution tracker.** A *flow* is the complete Python workflow. A *task* is one step inside it. A *deployment* saves a city and its schedule. A *run* is one execution with a unique ID. The runner executes Python inside Docker. The Prefect server stores schedules, task states, timestamps and logs in its own Docker volume. PostgreSQL holds the actual weather records and operational evidence. The flow run UUID connects the two.

### Follow one Chennai run

1. Every five minutes Prefect schedules Chennai, Bengaluru, Hyderabad, Mumbai and Delhi independently. Up to two city flows run at once. A delay in one city can queue another. The schedule is not a guarantee of a new observation.
2. **Fetch and preserve response** calls [Open-Meteo](https://open-meteo.com/en/docs) for temperature, humidity, precipitation and wind. Each HTTP attempt records latency, status or error. The original response bytes are saved before validation. Temporary failures allow up to two retries within the fetch task.
3. **Validate, transform and load** checks required fields, units, types, ranges and source time against receipt time. Rejected inputs create a quality record and quarantine entry. An invalid input never overwrites a good reading.
4. Valid data becomes one row per city and UTC observation time. A duplicate may finish as `unchanged`. A later correction can update the row. SQL views compute averages from available unique samples, including incomplete hours and days.
5. Inspect a flow run in Prefect, then use its UUID in PostgreSQL to find the request, task durations, quality result and build. The two systems can disagree if one is unavailable. Missing evidence must be disclosed.

## Run the platform

Use Windows PowerShell from the repo root, Git, Docker Desktop with Linux containers and an internet connection. The platform uses its own Compose file. The root Compose file runs the original checkout example.

```powershell
git clone --branch codex/weather https://github.com/KalpanaBhaskar/self_healing_agent.git
cd self_healing_agent
.\data_platform\start.ps1 -Browse -Lab
```

If you already have this branch, run only the last command. It sets up PostgreSQL, runs migrations and permission checks, builds the runner and starts scheduling. The optional switches start pgAdmin and prepare the isolated lab. They do not inject a failure. No model key is needed for this part. Allow several minutes for downloads and the first run.

| Open | What to look for |
|---|---|
| [Prefect](http://127.0.0.1:4200) | Deployments shows five cities. Open Runs → a city → task logs. Weather Lab appears after a lab run. |
| [pgAdmin](http://127.0.0.1:5050) | Sign in as `viewer@example.com` with `PGADMIN_LOGIN` from your local `data_platform/.env`. If prompted for the database password, use `PLATFORM_VIEWER`. Expand Hackathon Platform → Databases → platform → Schemas. |
| PostgreSQL on `127.0.0.1:55432` | Database `platform`. Inside Compose the address is `postgres:5432`. Use the reader role for integrations. |

Keep Docker running and the computer awake for continuous scheduling. Each teammate generates their own local passwords and database volumes. Keep the ignored `.env` private. Do not share the folder through cloud sync with other people. Never expose the local Prefect API publicly.

### Where the data lives

| PostgreSQL object | What it answers |
|---|---|
| `raw.ingestion_attempts`, `raw.source_payloads` | Which HTTP attempts occurred? What bytes were received? The checksum belongs to the original bytes. |
| `raw.weather_preview` | How can the local viewer read the weather JSON? |
| `processed.weather_readings` | Which observations passed validation? |
| `processed.weather_hourly`, `processed.weather_daily` | How many samples contributed to the temperature and humidity statistics? |
| `observability.quality_checks`, `raw.quarantine` | Which validation rule failed, and which input was rejected? |
| `observability.runs`, `observability.task_metrics`, `observability.metrics` | What ran, how long did it take, what changed, and how old was the observation when received? |
| `observability.builds` | Which source fingerprint, Git state and public configuration were used? |
| `observability.schema_history` | What columns and constraints existed on the weather readings table after each captured change? |
| `observability.lab_results` (lab only) | Which run failed, which schema version applied and what database or validation error was recorded? |

In pgAdmin open Query Tool for the platform database.

```sql
SELECT partition_key AS city, run_id, stage, outcome, duration_ms,
       retries, changed_rows, source_age_seconds, git_state, deployed_sha
FROM observability.metrics
ORDER BY started_at DESC, stage
LIMIT 10;
```

**Git and deployment:** The startup scripts read the local Git revision and working tree when building Docker images. A GitHub push does not update a running container. Rebuild after a code change. A clean build can record `deployed_sha`. A dirty or unknown build leaves it null. `base_sha` is the previous successful load's deployed revision for that city and can also be null. Use the source fingerprint for comparison, never as proof of a Git commit. There is no automatic deployment or live Git diff investigation yet.

## See a failure

Run the following after starting with `-Lab`. This sends four fresh Chennai requests through an on-demand Prefect flow. The operator controls the test environment. The investigator has no fault controls.

```powershell
.\tests\platform\run-lab.ps1 -Case all
```

| Run | Expected state | Evidence |
|---|---|---|
| Healthy | Completed | API response, validation pass and successful load |
| Schema change | Failed | The lab temporarily renames `humidity_pct`. The original loader raises PostgreSQL error 42703. Compare the previous and current column snapshots. |
| Data quality | Failed | The original payload remains intact. A separate validation copy lacks humidity. Check the failed rule and quarantine record. |
| Recovery | Completed | The controller restored the column and removed the test hook. A duplicate observation may be unchanged. |

Red runs here are expected. The script checks that failed runs did not change processed rows. To run just one, use `-Case schema` or `-Case quality`. If interrupted, use `-Case restore`. Watch **Weather Lab** in Prefect. Lab data persists in the separate `labdata` volume. To view it in pgAdmin, register host `labdb`, port `5432`, database `platform`, user `evidence_reader`, password from `LAB_READER`. No host database port is published for this service.

## Export evidence

Use Python 3.10 or 3.11 on the host for the export CLI. The scheduled Docker runner has its own Python environment. In a new checkout run the first two commands once.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r data_platform/requirements.txt
.\.venv\Scripts\python.exe -m data_platform.export_run --source lab
.\.venv\Scripts\python.exe -m data_platform.export_run --source live
.\.venv\Scripts\python.exe -m tests.platform.check_bundles
```

The lab default selects the latest failed run. Live selects the latest success. Add `--run-id YOUR_UUID` to choose a specific completed run from the matching database. The operator runs the exporter with Docker access. It queries PostgreSQL as `evidence_reader` and filters Prefect logs locally. Never give an agent the Docker socket, operator scripts or admin credentials.

**Output:** `output/runs/<run-id>/`. Existing bundles are preserved. Share one reviewed folder at a time. Actual database records, generated bundles, private test answers and passwords are excluded from Git.

| File | Purpose |
|---|---|
| `signal.json` | Initial symptom and identifiers. This is an exported example, not an automatic alert. |
| `run.json` | Run, time, city, request, status and version metadata |
| `raw.json` | Allowlisted weather fields when available. It is a projection, not the original response bytes. |
| `validation_input.json` | Projected test copy if a failed validation used one |
| `task.log` | Selected Prefect messages with timestamps and source IDs when available |
| `evidence.json` | Attempts, metrics, quality results, up to two relevant schema snapshots and optional lab event |
| `manifest.json` | Bundle file checksums and evidence gaps. Review for omissions before drawing conclusions. |

### Run the starter reporter

```powershell
docker compose up --build
```

This root command reads `sample_incident/` and writes the checkout example to `output/`. For a local exported bundle, install the starter dependencies in a separate environment and pass its directory to the CLI.

```powershell
python -m venv .venv-agent
.\.venv-agent\Scripts\python.exe -m pip install -r requirements.txt
.\.venv-agent\Scripts\python.exe main.py --input output/runs/YOUR_UUID --output-dir output/reports
```

Replace `YOUR_UUID` with the exported folder name. The CLI produces `*_approval_package.json`, `*_approval_package_report.html` and `*_trace.jsonl`. It currently uses a deterministic playbook fallback and reports insufficient evidence for root cause. Its confidence score and pending decision are placeholders. It does not call an LLM, use the live MCP tools, or execute fixes. See [starter reference](STARTER_CODE_REFERENCE.md).

## Team handoff

| Owner | Existing code and next integration step |
|---|---|
| 1 — platform | [Flow](data_platform/flow.py), [shared HTTP pipeline](data_platform/pipeline.py), [migrations](database/migrations/), [lab](tests/platform/run-lab.ps1) and [exporter](data_platform/export_run.py). Run the live stack and provide evidence. |
| 2 — monitoring and MCP | Extend [starter servers](mcp_servers/). Read Prefect states and restricted SQL views. Detect, group and dispatch symptom-only alerts. Connect live and bundle adapters. |
| 3 — investigation | Extend [orchestrator](agent/orchestrator.py) and [playbooks](agent/playbooks/). Retrieve evidence on demand, compare alternatives, verify time and impact, and report uncertainty. |
| 4 — integration and review | Preserve [CLI](main.py) and [package schema](schemas/approval_package.json). Wire alerts to the agent, add reviewer UI, integration tests and usage reporting. |

**Reader contract:** Use `evidence_reader` with the locally generated `PLATFORM_READER` or `LAB_READER`. Query `observability.run_evidence`, `metrics`, `quality_evidence`, `weather_evidence` and `schema_history` in the correct environment. Join on run ID and request ID. Lab schema versions are local to the lab. Prefect runs and tasks are available through the [local API docs](http://127.0.0.1:4200/docs). Restrict any agent-facing gateway to bounded read operations.

**Scope limits:** The reusable connector currently handles HTTP GET with JSON. The [orders example](data_platform/datasets/orders.py) uses simulated HTTP in tests. New formats, authentication, pagination and streams need adapters. Schema history tracks one table from installation onward. Only two failure classes have live lab scenarios. Autonomous alerting, verified AI diagnosis, full nine-class coverage and the Level 2 human decision workflow remain open. Never apply a recommendation automatically.

## Verify and stop

After at least one successful weather reading, run these from the repository root.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests/platform -v
.\.venv\Scripts\python.exe -m tests.platform.check_pipeline -v
.\.venv\Scripts\python.exe -m tests.platform.fault_lab
```

The integration checks roll back synthetic orders and summary inputs. The last command runs a separate disposable replay without Prefect. Keep the private report outside agent inputs.

To pause automatic requests, stop the runner first. To stop the whole platform without deleting volumes, run the second command too.

```powershell
docker compose -f data_platform/compose.yaml --profile schedule stop runner
docker compose -f data_platform/compose.yaml --profile "*" stop
```

For troubleshooting and manual ingestion see the [operations guide](data_platform/README.md). Weather data is provided by [Open-Meteo](https://open-meteo.com/). Review its terms and usage limits before continuous deployment. This local demo uses five requests every five minutes before retries.

---

## Person 04 – Reviewer Dashboard

### Purpose

The Streamlit reviewer dashboard (`dashboard/app.py`) provides a **read-only Level 1 review interface** for incident investigation outputs produced by `main.py`. It displays diagnosis, impact, evidence IDs, execution traces, security flags, and the existing escaped HTML review report without executing remediation or modifying source files.

### Prerequisites

- Python 3.11+ (tested locally with Python 3.13.1 in `.venv`)
- One or more generated incident reports in `output/` (or a custom directory containing `*_approval_package.json`)

### Virtual environment & dependency setup (Windows PowerShell)

```powershell
cd d:\PROJECTS\IITM\self_healing_agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

`requirements.txt` includes `streamlit>=1.36.0` and `pytest>=8.0.0` alongside the starter dependencies.

### Launch the dashboard

Optional: generate the starter checkout demonstration report if `output/` is empty:

```powershell
.\.venv\Scripts\python.exe main.py --input sample_incident/signal.json --output-dir output
```

Run the dashboard:

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

### How reports are discovered and loaded

`dashboard/report_loader.py` is independent of Streamlit and strictly read-only. It scans the configured output directory (default: `output/`) for files ending in `_approval_package.json` and pairs each with matching files sharing the same prefix:

| File | Pattern | How it is used |
|---|---|---|
| JSON report | `<prefix>_approval_package.json` | Parsed and validated against `schemas/approval_package.json` using `jsonschema` (`Draft202012Validator`) |
| HTML report | `<prefix>_approval_package_report.html` | Loaded on demand and displayed read-only inside an embedded frame |
| JSONL trace | `<prefix>_trace.jsonl` | Parsed line-by-line; malformed lines are skipped with warnings; records are grouped by `run_id`, sorted when all timestamps in a run are valid finite numbers, and used to compute execution duration |

The sidebar incident selector is keyed by the unique `package_path`, so duplicate `incident.id` values across different files remain distinguishable.

### Dashboard sections

- **Sidebar:** configurable output directory, reload button, incident selector, and demo-data indicator (`INC-2027-DEMO`).
- **Header & Warnings:** `Level 1 — Diagnosis Only — No Remediation Executed` banner, demo warnings, schema validation errors, loader warnings, and skipped malformed JSONL lines.
- **Incident Overview:** incident ID, severity, decision status, real/demo classification, domain, and first affected component.
- **Root Cause Analysis:** symptom, root cause, summary explanation, confidence score (with progress bar when in `0.0–1.0`), and causal chain with cited evidence IDs.
- **Impact Analysis:** upstream components, downstream consumers, grouped alerts, and severity justification.
- **Investigation Details (expandable):** timeline, hypotheses table, rejected hypotheses, supporting evidence IDs, and missing evidence.
- **Execution Trace:** tool-call counts from `loops`, trace run selector (for multi-run JSONL files), run duration, ordered investigation stages, token usage label, and expandable raw JSONL records.
- **Security Information:** injection attempts and masked secret field counts.
- **Existing HTML Report (expandable):** read-only view of the original generated HTML report.
- **Remediation Scope Note (collapsed):** informational Level 1 boundary notice only; no Approve, Reject, or Execute controls.

### Current limitations

- Starter reports contain evidence **IDs only** (`E-000`, `E-001`, …); full evidence payloads are unavailable until MCP/agent integration adds them.
- Token usage is not emitted by the starter trace and is labeled `Unavailable`.
- `INC-2027-DEMO` is starter demonstration data, not live Open-Meteo or Prefect pipeline output.
- Exported Person 01 bundles (`output/runs/<run_id>/`) are not approval packages; run `main.py --input output/runs/<run_id> --output-dir output` to generate dashboard-ready outputs.
- Streamlit 1.69+ emits deprecation warnings for `use_container_width` and `st.components.v1.html` (cosmetic only; functionality is unaffected).

### Run the report loader tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_report_loader.py -v
```

All tests use temporary directories and synthetic fixtures and never modify files under `output/`.
