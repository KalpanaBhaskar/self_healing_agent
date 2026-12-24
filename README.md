# SHAASTRA 2027 | Self-healing data platform

This Level 1 demo investigates failed pipeline runs and prepares evidence for a human reviewer. Start with the [recording guide](DEMO.md) or see [platform operations](data_platform/README.md).

## Run the platform

Open Docker Desktop in Linux container mode. From PowerShell in the repository on the `codex/integration` branch, run

```powershell
.\Start-Demo.ps1
.\Check-Demo.ps1
```

Allow one five-minute schedule on first launch. Open [Current](http://127.0.0.1:8501) for investigations, [Prefect](http://127.0.0.1:4200) for flow history and [pgAdmin](http://localhost:5050) for tables. Run `.\Check-Demo.ps1 -Rehearse` to exercise all four lab runs and check the new diagnoses and citations. See [DEMO.md](DEMO.md) for shutdown and recovery.

## How a failure reaches the dashboard

1. **Platform** — The runner requests Open-Meteo observations for five cities every five minutes. Prefect tracks execution states and logs. PostgreSQL stores raw responses, checks, processed readings and run metadata. The on-demand lab uses a separate database.
2. **Detection and evidence** — The review service polls recent database runs every three seconds. A failed run triggers detection and a SQLite alert. The in-process adapter reads PostgreSQL evidence with restricted credentials and queries Prefect logs. A failure before the run is recorded may go undetected.
3. **Diagnosis** — LangGraph retrieves evidence and checks candidate causes against the same run. The demo uses deterministic logic and a simulated model. It does not call a hosted LLM or remote MCP server. New sources need their own ingestion, validation and evidence mappings.
4. **Review** — Select a failed run to inspect the diagnosis, competing explanations, evidence and trace. The service keeps JSON approval packages, JSONL traces and HTML reports in `output/integrated/`. The agent cannot apply repairs. The lab controller restores the test conditions.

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
