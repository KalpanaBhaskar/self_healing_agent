# SHAASTRA 2027 | Incident investigation and Level 2 Git attribution

Five weather pipelines run on a five-minute schedule. When a recorded load fails, the reviewer gathers evidence, asks **Groq** for a classification and causal explanation, checks the claims and produces a report for a human operator. The live reviewer requires Groq. Offline unit tests still use fixtures and mock providers.

[Platform operations](data_platform/README.md) · [Groq console](https://console.groq.com/keys)

## Validate and demonstrate Level 2

Open [Groq coverage](http://127.0.0.1:8501/coverage) to inspect saved results and run commands for all nine classes. See the [recording walkthrough and nine-class test matrix](LEVEL2_DEMO.md). Run `./Check-Level2.ps1` to test the integrated workflow offline and `python -B -m level2.preflight` to inspect completed reviews, recorded usage and dashboard health.

## Level 2 review on the local dashboard

Open [the dashboard](http://127.0.0.1:8501) and select a completed investigation. Choose **Level 2 review** above the trace tabs. New reports queue automatically. For an older report, select **Generate review** once. This sends selected, sanitized evidence to Groq and uses quota. If Groq is unavailable, the original report remains accessible. Wait for quota to recover before retrying.

1. Check the incident summary and uncertainties. Expand **Impact and Affected Components** to distinguish observed impact from possible impact.
2. Inspect the proposal, risks, validation steps, rollback plan and evidence references. The model receives shortened excerpts. The local report retains the full evidence.
3. Use **Review decision** to enter your name and reason. Requesting further investigation also requires a question. Each version accepts one decision. False alarms require none. A decision records your assessment and never executes a fix. Choose **Request more investigation** to queue another analysis. The worker rechecks the saved evidence and asks Groq to address the question. It does not fetch new telemetry or run a fix. The latest page refreshes until the next version is ready. Select a version number to compare the reports. If the model is unavailable, use **Retry investigation** after the quota recovers. The original decision and report remain unchanged.
4. Reopen the review to see decision history. JSON and HTML downloads reflect the original package. The separate history is available at `/api/review/{run_id}/history`.

To repeat a lab scenario, run the same command again (for example, `./Run-FailureLab.ps1 -Case lookup`). A fresh run has its own ID. Matching failures within the grouping window (default 10 minutes from the lead run) can share an investigation. To get an independent decision, use a new run outside that window. An approved or rejected package stays closed.

Local files live in `output/integrated/level2/` with one JSON and HTML pair per version. Decisions and returns share `output/integrated/review.sqlite3`. Keep this local-only dashboard private. Reviewer names are self-reported.

## Level 2 team handoff

Run `python -B -m level2.platform` from the repository root for three offline contract checks. See the [team interface and example packages](level2/platform/README.md) for individual assignments and testing instructions. On a completed report, **Download team JSON** exports the input for the next investigation stage. Treat live exports as private data.

The trace graph opens in plain English. Select **Show technical details** to see the original diagnostic wording, or select any card for the underlying records. The summaries use the existing evidence locally and make no extra model calls.

## What changed since Level 1

Level 1 runs five scheduled weather pipelines, preserves raw data in PostgreSQL and uses Prefect and Groq to investigate failed loads. Its Weather Lab can reproduce a renamed database column and a missing input field. Level 2 adds a second question to each investigation — **did a deployed code change cause the failure?**

| Area | Level 1 | Added in this branch |
| --- | --- | --- |
| Deployment tracking | Recorded build fingerprints and Git metadata | Links each run to a registered Docker image and checks the last healthy deployment for the same city and environment. |
| Git evidence | Operators compared revisions manually | Read-only Git tools compare selected source files from verified revisions. The reviewer uses snapshots, so a newer GitHub push cannot stand in for deployed code. |
| Source location | Reports included logs and database errors | Matches Prefect traceback frames to deployed files, functions and lines, then checks SQL references or changed field lookups against runtime evidence. |
| Diagnosis | Explained the incident and cited evidence | Adds a separate Git verdict. The agent names a commit only when the evidence isolates the edit that caused the failure. |
| Dashboard | Showed reports and investigation events | Adds plain-language explanations, expandable evidence, run IDs and an interactive trace graph. |
| Failure testing | Schema and data quality scenarios | Adds eight isolated Git scenarios, including a faulty commit followed by a harmless one and a faulty commit that was never deployed. |

**Try the multi-commit demo.** After startup, run `.\Run-GitLab.ps1 -Case multi`. Select the printed failed run ID in Weather Lab. Under **Overview → Git attribution**, compare **Introduced by** with **Deployed**. Open **Trace graph** to inspect the evidence behind the verdict.

The reviewer remains read-only. The lab script runs the healthy image again after the deliberate failure. It does not demonstrate automatic repair or production rollback.

## Start from a fresh checkout

Use Windows PowerShell, Git, Docker Desktop with Linux containers and a recent Docker Compose v2 with environment-backed secrets. Internet access is needed for weather data, Groq and initial image downloads.

~~~powershell
git clone --branch feature/level2-git-investigation https://github.com/KalpanaBhaskar/self_healing_agent.git
cd self_healing_agent
notepad .env
~~~

In the repository root, save one line `GROQ_API_KEY=your_key_here` with your own key. Alternatively set the Windows user variable GROQ_API_KEY. Never commit or record the key. The process variable takes priority, then the root file, then the Windows user setting. The separate `data_platform/.env` holds generated database and pgAdmin credentials. Keep it with the database volumes.

~~~powershell
.\Start-Demo.ps1
.\Check-Demo.ps1
.\Check-Demo.ps1 -Rehearse -RequireGroq
~~~

Allow one schedule on a fresh machine. The first check reads status. Rehearsal makes four Chennai requests and uses Groq quota. Expect two deliberate failed runs between two successful ones. A pass requires fresh reports for both failures, matching Groq model usage, verified diagnoses, resolved citations and read-only flags.

| Open | What to inspect |
|---|---|
| [Current](http://127.0.0.1:8501) | Scheduled city history and Weather Lab incidents. Present hides the city cards. |
| [Prefect](http://127.0.0.1:4200) | Flow and task states, duration, retries and logs. Match the run ID and timestamp. |
| [pgAdmin](http://localhost:5050) | PostgreSQL tables and restricted views. Credentials stay in the platform environment file. |

## Live data flow

~~~mermaid
flowchart LR
    A[Prefect scheduler] --> B[Five city runs]
    B --> C[Open-Meteo]
    C --> D[Raw bytes and HTTP attempts]
    D --> E{Validation passes?}
    E -->|Yes| F[Processed readings]
    E -->|No| G[Quarantine]
    B --> H[Run and task metadata]
    F --> H
    G --> H
    H --> I[Read-only reviewer]
    J[Prefect logs] --> I
~~~

The weather runner stores the original response before validation. A successful HTTP request alone cannot prove the load succeeded. Prefect controls when work starts. PostgreSQL preserves the operational facts the agent checks.

## Read an investigation as a graph

Select a failed run in Current and open **Trace graph** after its report is available. **Present** gives the graph the full dashboard width. The graph uses stored report and trace data, so opening it does not run another model request.

- Follow the signal through the evidence cited by the report's causal steps to the final finding. Arrows show how evidence supports a conclusion. They do not imply that one tool caused another to run.
- Select an evidence card to see its records and matching tool calls. The numbers refer to event sequence IDs in **Trace**. Baseline records are labelled separately.
- **Ruled out** shows rejected hypotheses. **Additional checks** lists calls outside the cited chain. **Execution order** groups consecutive events by their recorded stage, preserving repeated investigation rounds.
- A missing citation does not create an evidence card. The graph only marks a cause as confirmed when the report is confirmed, verification passed and the referenced records are present.

## From signal to report

~~~mermaid
flowchart TD
    A[Live or lab run marked failed] --> B[Detector and SQLite alert ledger]
    B --> C[LangGraph gathers initial evidence]
    C --> D[Groq classification]
    D --> E[Select playbook and test hypotheses]
    E --> F[Retrieve run facts and comparisons]
    F --> G[Groq drafts cited causal chain]
    G --> H{Verification}
    H -->|More evidence within budget| E
    H -->|Invalid citation within budget| G
    H -->|Stop| I[Corroborate against run records]
    I --> J[Report and trace for human review]
    G -->|Provider unavailable| K[Show error and retry]
~~~

- **Monitoring** polls roughly every three seconds, reads up to 180 recent records per database, checks Prefect states and deduplicates alerts by symptom. The integrated trigger is a finished failed database run. The latest scheduled run per city raises a warning after 10 minutes running, 15 minutes without a new start, or a source observation older than 30 minutes at ingestion. Warnings are separate from diagnosis. A worker that stops before recording a failure can require manual inspection.
- **Evidence** comes from a local read-only adapter, PostgreSQL views and the Prefect API. The agent has no lab controls. It does not need a remote MCP server.
- **Reasoning** uses Groq's OpenAI-compatible endpoint and `openai/gpt-oss-20b`. Selected signal fields, excerpts of masked operational evidence, timeline and hypotheses leave the machine. Use only data approved for external processing. Model calls consume account quota. Avoid sensitive content in logs.
- **Verification** checks evidence IDs, unsupported claims and deployment attribution. For column changes and missing fields, local cross-checks can replace the model draft with a precise finding derived from observed facts. Trace records the draft. Evidence score is a coverage heuristic. No automatic repair is executed.
- **Review** shows Overview, Evidence, Hypotheses and Trace. Check the provider on the individual report. Old reports retain their original model even after a restart. Download report exports JSON. Generated JSON, HTML, trace JSONL, SQLite memory and checkpoints stay in `output/integrated/`.

## Isolated failure lab

~~~mermaid
flowchart LR
    A[Operator] --> B[Weather Lab flow]
    B --> C[Live Chennai response]
    C --> D[Separate lab database]
    D --> E{Test case}
    E -->|Schema| F[Loader refers to renamed column]
    E -->|Quality| G[Validation copy lacks humidity]
    E -->|Healthy| H[Successful load]
    F --> I[Failure investigation]
    G --> I
    I --> J[Human reviews evidence]
~~~

The controller restores the test condition. A subsequent healthy run checks recovery. The main database is independent.

## Operations and troubleshooting

| Symptom | Action |
|---|---|
| Missing key or HTTP 401 | Replace the root key locally, then run `.\Start-Demo.ps1 -ReviewOnly` with the platform running. |
| HTTP 404 | Check model access at [Groq models](https://console.groq.com/docs/models). Set `$env:GROQ_MODEL` to an available JSON-capable model and restart the reviewer. |
| HTTP 429 | Wait for quota to reset. The reviewer retries with backoff. Avoid repeated rehearsals. |
| No report | Check `docker logs --tail 40 self_healing_agent-review-1` and Prefect. A provider error does not produce a simulated report. |
| Weather HTTP errors | Check Scheduled and the source response. Repeat the lab only when the upstream service is healthy. |

**Scope.** The supplied live adapter is weather-specific. Adding a source requires ingestion, quality rules and mappings into the evidence contract. For a new failure class add a playbook under `agent/playbooks/`, expose the required read-only evidence and test against both positive and negative examples. The standalone detector supports more signal types than the running reviewer. Broad unseen-incident coverage, automatic repairs and production load capacity are outside this rehearsal.

## Where the data lives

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

**Git and deployment:** The startup scripts read the local Git revision and working tree when building Docker images. A GitHub push does not update a running container. Rebuild after a code change. A clean build can record `deployed_sha`. A dirty or unknown build leaves it null. `base_sha` is the previous successful load's deployed revision for that city and can also be null. Use the source fingerprint for comparison, never as proof of a Git commit. The reviewer compares read-only snapshots of deployed revisions. A push alone never changes the running deployment.

## Level 2 · Tasks 1E and 1F

**1E decides whether a deployed change explains a failure.** The dashboard shows the result under **Overview → Git attribution** and **Trace graph**. Select the Git attribution card to inspect the supporting records. Earlier reports retain their original details.

```mermaid
flowchart LR
  A[Failed Prefect run] --> B[Identify deployed image and revision]
  B --> C[Find last verified healthy run for the same partition]
  C --> D[Compare source snapshots and traceback]
  D --> E[Check input responses or database errors]
  E --> F[Report Git verdict and evidence]
```

Groq investigates the incident. Python checks the evidence and generates the Git explanation from the verdict and run records. A confirmed incident can still have an inconclusive Git verdict.

| Git verdict | Meaning |
| --- | --- |
| Confirmed | A verified lookup failure matches a source edit and both API responses. Exactly one commit changed that file in the inspected range. |
| Probable | A changed lookup or SQL reference fits the failure, but proof is incomplete. |
| Unrelated | No new revision was deployed or the inspected runtime files were identical. This does not exclude a pre-existing bug. |
| Inconclusive | The comparison is unavailable or cannot establish a cause. |
| Not applicable | No active failure was established. |

Only confirmed attribution names a responsible commit. The normal exporter captures 12 recent revisions. The comparison follows up to 20 first-parent revisions and stops at merges. Missing intermediate snapshots, multiple edits to the failing file or a truncated diff prevent a definitive commit assignment. The inspected scope covers selected platform code, configuration and SQL migrations. See [snapshot rules](adapters/git_snapshot.py).

**1F tests the decision with real local commits.** Start Docker Desktop and use Python 3.10+ and Git on the host. From the repository root with the environment configured, run the startup command if stopped, then run one case.

~~~powershell
.\Start-Demo.ps1
.\Run-GitLab.ps1 -Case multi
~~~

The operator script creates a separate repository under `output/git-lab`, builds temporary images, records deployments in the lab database and runs a healthy load, a deliberate failure and a healthy load again. The last load is a scripted control. The reviewer has no repair permissions. The script compares the Groq-backed report with the expected result and prints the failed run ID. It keeps the repository and evidence locally and removes temporary image tags.

Open [Weather Lab](http://127.0.0.1:8501), select the failed run with that ID and compare **Introduced by** with **Deployed**. In [Prefect](http://127.0.0.1:4200), check the three Weather Lab runs. A red middle run is expected.

| Case | Controlled difference | Expected Git verdict |
| --- | --- | --- |
| multi | Bad lookup followed by a documentation commit | Confirmed, earlier edit |
| lookup | Only the bad lookup | Confirmed |
| sql | INSERT names an absent column | Probable |
| config | A setting changes the key selected at runtime | Inconclusive |
| docs | Documentation changes, then local HTTP 503 | Unrelated |
| undeployed | Bad commit exists only in Git, then local HTTP 503 | Unrelated |
| unknown | Failed build lacks deployment metadata | Inconclusive |
| upstream | Same revision, local HTTP 503 | Unrelated |

Use `-Case all` for the full sequence. Each case uses live weather for its healthy runs, Prefect, lab PostgreSQL and Groq quota. The 503 cases use a temporary loopback server for the failed request only. If the report is pending, check the dashboard reviewer status and Groq limits before rerunning.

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
