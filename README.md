# Current • Evidence-backed incident investigation

**SHAASTRA 2027 · Self-Healing Platform · Level 2**

**Submission documents** &nbsp; [Architecture for Levels 1 and 2 (PDF, 4 pages)](docs/Current_Architecture.pdf) &nbsp; | &nbsp; [AI usage declaration (PDF, 2 pages)](docs/Current_AI_Usage.pdf)

Current takes one abnormal pipeline signal, investigates the relevant run, and gives an engineer a proposed response with evidence, uncertainty, risks, validation and rollback guidance. **The workflow ends at human review.** Approval records a decision. No agent deploys code, edits a table, grants access or reruns the pipeline.

[Start locally](#start-from-a-fresh-checkout) · [Architecture](#system-architecture) · [Try a failure](#first-investigation) · [Nine scenarios](LEVEL2_DEMO.md) · [Add a failure class](#extend-the-investigator) · [Troubleshooting](#operations-and-troubleshooting)

**Example.** A weather load fails with a missing field. Both the successful and failed responses contain `temperature_2m`. The deployed code now requests `air_temperature`. Current compares the failing line with the previous deployment, cites the responses and proposes restoring the lookup. If the evidence does not isolate an edit, the Git verdict remains uncertain.

## What runs where

| Component | Responsibility |
|---|---|
| [Data platform](data_platform/README.md) | Prefect schedules five city partitions every five minutes. Python fetches Open-Meteo data and records the raw response before validating and loading it. |
| [Monitoring](monitoring/README.md) | Poll run facts and metrics, detect abnormal signals, group related failures and follow recovery. |
| [Evidence adapters](adapters/README.md) | Serve authorized operational views, Prefect records and bounded Git snapshots through read-only tools. |
| [Investigator](agent/graph.py) | A LangGraph state machine selects a playbook, tests competing causes, reconstructs a timeline and verifies a cited diagnosis. |
| [Impact](level2/evidence/README.md) and [recommendations](level2/advice/recommender.py) | Map observed and possible effects, sanitize evidence, request Groq advice and verify it before publication. |
| [Dashboard](dashboard/live.py) and [review service](dashboard/reviews.py) | Show the trace and approval package, record one decision per version and handle follow-up questions. |

## System architecture

```mermaid
flowchart TB
  subgraph Workload["1 • Data processing"]
    A[Prefect schedule] --> B[City flow]
    C[Open-Meteo] --> B
    B --> D[(Raw payloads)]
    D --> E{Quality checks}
    E -->|Pass| F[(Processed readings)]
    E -->|Reject| Q[(Quarantine)]
  end
  subgraph Evidence["2 • Evidence and detection"]
    B --> O[(Run facts and metrics)]
    E --> O
    F --> O
    A --> L[Prefect states and logs]
    G[Committed Git snapshots] --> T[Read-only evidence tools]
    D --> T
    O --> T
    L --> T
    O --> M[Detect and group alerts]
  end
  subgraph Review["3 • Investigation and human review"]
    M --> R[LangGraph investigation]
    T --> R
    R --> V[Verify diagnosis and citations]
    V --> I[Map impact]
    I --> P[Propose and verify advice]
    P --> H[Versioned JSON and HTML]
    H --> U{Engineer decision}
    U -->|Approve or reject| J[(Decision log)]
    U -->|Request investigation| K[Saved question and original evidence]
    K --> I
  end
  X[Groq hosted models] <--> R
  X <--> P
```

Only the ingestion process writes weather data. The reviewer reads operational evidence and writes its own reports, traces, history and decisions. The return arrow reuses the saved evidence for another recommendation. It cannot trigger the weather pipeline.

### Why these choices

| Choice | Reason | Trade-off |
|---|---|---|
| Prefect plus LangGraph | Prefect answers when a job ran and which task failed. LangGraph controls what the agent investigates next. Independent execution keeps a slow model call out of ingestion. | Two services have different identifiers and failure modes. Correlate by run ID and time. |
| PostgreSQL plus local SQLite | PostgreSQL stores operational facts and a separate history service persists incident lifecycle. SQLite keeps local deduplication, checkpoints and review decisions across restarts. | The review worker is designed for a single local deployment. Multiple replicas need coordinated storage and job ownership. |
| Original bytes plus processed tables | Comparing raw, validated and loaded values separates source defects from internal transformations. | Retained payloads need access controls and a retention policy. |
| Dynamic YAML playbooks plus Python checks | A model can suggest a hypothesis. Code controls tool access, budgets, evidence references and the final gate. | New evidence types need an adapter and tests. Confidence is a heuristic, not a probability. |
| Deployment snapshots | A recent push alone cannot establish what executed. A bounded snapshot limits the code visible to the reviewer. | Missing history, dirty builds and ambiguous edits can prevent attribution. |
| Docker isolation | The lab uses separate storage. PostgreSQL drills use temporary containers without external networking. | Real external services, network conditions and Groq quotas can still affect demonstrations. |

### Deployment boundaries

```mermaid
flowchart LR
  Operator[Operator on Windows] --> Start[Start-Demo.ps1]
  Start --> P[Platform Compose project]
  Start --> R[Review Compose project]
  P --> PF[Prefect 4200]
  P --> DB[(Platform PostgreSQL)]
  P --> LB[(Weather Lab PostgreSQL)]
  P --> PG[pgAdmin 5050]
  R --> UI[Current 8501]
  R --> HS[(Incident history)]
  UI -->|Restricted reads| DB
  UI -->|Restricted reads| LB
  UI -->|Flow states| PF
  UI --> Files[Local reports and SQLite]
  UI -->|Selected masked context| Groq[Groq API]
```

Keep the demo on localhost. The reviewer uses restricted data credentials and a Docker secret for Groq. PostgreSQL runs inside Docker. Keep its volumes and generated environment files together between sessions. Closing the browser leaves containers running.

## Start from a fresh checkout

Use Windows PowerShell, Python 3.10+ on PATH, Git, Docker Desktop with Linux containers and a recent Docker Compose v2 with environment-backed secrets. Internet access is needed for weather data, Groq and initial image downloads.

~~~powershell
git clone --branch main https://github.com/KalpanaBhaskar/self_healing_agent.git
cd self_healing_agent
notepad .env
~~~

In the repository root, save one line `GROQ_API_KEY=your_key_here` with your own key. Alternatively set the Windows user variable GROQ_API_KEY. Never commit or record the key. The process variable takes priority, then the root file, then the Windows user setting. The separate `data_platform/.env` holds generated database and pgAdmin credentials. Keep it with the database volumes.

~~~powershell
.\Start-Demo.ps1
.\Check-Demo.ps1
# Optional paid API rehearsal after the scheduled runs appear
.\Check-Demo.ps1 -Rehearse -RequireGroq
~~~

Allow one schedule on a fresh machine. The first check reads status. Rehearsal makes four Chennai requests and uses Groq quota. Expect two deliberate failed runs between two successful ones. A pass requires fresh reports for both failures, matching Groq model usage, verified diagnoses, resolved citations and read-only flags.

| Open | What to inspect |
|---|---|
| [Current](http://127.0.0.1:8501) | Scheduled city history and Weather Lab incidents. Present hides the city cards. |
| [Prefect](http://127.0.0.1:4200) | Flow and task states, duration, retries and logs. Match the run ID and timestamp. |
| [pgAdmin](http://localhost:5050) | PostgreSQL tables and restricted views. Credentials stay in the platform environment file. |

## First investigation

1. Start with `.\Start-Demo.ps1`. In [Current](http://127.0.0.1:8501/) watch **Scheduled** for new runs. [Prefect](http://127.0.0.1:4200) shows the matching flow. Healthy flows alone do not create failure reports.
2. Run `.\Run-FailureLab.ps1 -Case lookup`. The operator creates an isolated repository and runs a healthy build, a broken build and a healthy control. Copy the failed run ID. The final control is scripted by the operator.
3. Select **Weather Lab** and the matching failed run. Review **Overview**, **Trace graph**, **Possible causes** and **Activity log**. Compare the actual run ID, evidence citations, deployment and source line.
4. Choose **Open review**. Inspect the affected components, proposal, risks, validation and rollback. To test the return path, enter your name, a reason and “Which field is present in both responses?” Choose **Request more investigation**. Compare versions 1 and 2.
5. Open [Groq coverage](http://127.0.0.1:8501/coverage) to see verified reviews by class. A clean clone starts without prior reports. A saved example does not establish current API availability or model accuracy.

### How a recommendation becomes a decision

```mermaid
sequenceDiagram
  participant Engineer
  participant UI as Review service
  participant Store as Local files and SQLite
  participant Agent as Evidence and advice
  participant Model as Groq
  Agent->>Model: Send selected evidence and impact
  Model-->>Agent: Proposed action and citations
  Agent->>Agent: Check references, target and read-only flags
  Agent->>Store: Save v1 JSON and HTML
  Engineer->>UI: Inspect version and submit decision
  UI->>Store: Check latest version and append decision
  alt Approve or reject
    UI-->>Engineer: Show recorded decision and stop
  else Request more investigation
    UI->>Store: Reserve next version and save question
    UI->>Agent: Reload original report and question
    Agent->>Model: Reassess the evidence
    Model-->>Agent: Answer and updated recommendation
    Agent->>Store: Verify and link next version
    UI-->>Engineer: Compare versions and decide again
  end
```

A false alarm needs no approval. The server rejects duplicate decisions and stale versions. If a provider request fails, the saved question remains available for retry. The follow-up re-examines captured evidence. It cannot discover telemetry that was never captured.

## Investigation framework

### Detection and correlation

A run can finish successfully while delivering stale, duplicate or implausible values. The monitor checks failed tasks alongside configured freshness, duration, value and batch-volume signals. [Grouping](monitoring/grouping.py) compares compatible facts within a configurable window, normally ten minutes. For example, matching SQL failures need the same environment, dataset, task, deployed revision, schema version, SQLSTATE and normalized error digest. Each member retains its run ID. Weak matches remain separate.

The [lifecycle tracker](monitoring/LIFECYCLE.md) follows affected partitions and subsequent healthy observations. A human decision alone cannot mark an incident recovered. See [freshness](monitoring/FRESHNESS.md), [values](monitoring/VALUES.md), [volume](monitoring/VOLUME.md) and [combined signals](monitoring/SILENT.md).

### What the agent can ask

| Tool examples | Evidence and use |
|---|---|
| `get_task_logs`, `get_pipeline_runs`, `get_metrics` | Locate the earliest failing task, time and healthy comparison. |
| `get_raw_response`, `get_quality_results` | Compare original input with the validation record. |
| `get_sql_errors`, `get_schema_history` | Separate a changed destination contract from a bad query. |
| `get_deployed_version`, `get_last_healthy_version` | Establish which revisions ran in the affected partition. |
| `get_changed_files`, `get_commit_diff`, `get_runtime_location`, `find_symbol` | Connect the failing frame to a bounded set of source changes. |

The model proposes a class and drafts the explanation. Python controls which tools run, checks evidence IDs, evaluates supporting and conflicting observations and limits the search. Defaults allow three investigation rounds, 40 evidence calls and one re-evaluation. A high score cannot replace missing deployment evidence. The [playbooks](agent/playbooks/) include a generic fallback for unfamiliar failures.

### Handoff contract

```mermaid
flowchart LR
  A[Signal and report] --> B[Context with run ID and version]
  B --> C[Impact and dependencies]
  B --> D[Groq advice]
  C --> D
  B --> E[Validate package]
  C --> E
  D --> E
  E --> F[Read-only report and separate decision log]
```

The [contract validator](level2/platform/__init__.py) checks identity, version, references and read-only flags at every boundary. Observed impact needs citations. Downstream dependencies may be merely possible. A weak or ungrounded recommendation can be downgraded to a request for evidence. **Uncertain** describes the diagnosis. **Verification passed** describes the advice checks. Neither is human approval.

## Extend the investigator

To support a new failure class such as delayed message delivery:

1. Define the intake signal and a repeatable positive case, then add a healthy control and a misleading symptom from another class.
2. Copy a nearby [YAML playbook](agent/playbooks/data_pipeline_failure.yaml) to a new file under `agent/playbooks/`. Give it a unique `failure_class`, domain, symptoms, indicators, alternative causes, required and optional evidence, investigation steps and conditions for support, rejection and missing information.
3. Reuse existing read-only tools where possible. For a new source, implement a restricted adapter that returns evidence IDs, source, locator, timestamp, run ID and sanitized payload, or states why evidence is missing. A queue integration could expose lag and consumer restart history.
4. Add source-specific checks for any new claim or proposed action. Include contradictory evidence, false alarms, missing telemetry and malicious log text in tests. Update [coverage](level2/coverage.py) separately if the class should appear in the evaluation matrix.
5. Rebuild the reviewer. The [registry](agent/playbooks.py) discovers YAML on startup. Run `.\Check-Level2.ps1` and inspect the trace of a new example. Keep expected answers in the test harness.

**Adding a dataset** also requires an ingestion adapter, data contract, persistence rules and partition mapping. The live implementation is weather-specific. The evidence and review interfaces can be reused.

## Run a local incident bundle

For a standalone diagnosis, use Python 3.11 with the [agent dependencies](agent/requirements-person3.txt). Supply an alert JSON containing `alert_id`, `run_id`, `task`, `signal` and an ISO timestamp. Under `bundle/runs/<run_id>/` place `run.json`, `task.log` and, where available, `raw.json`. See [the CLI guide](agent/README.md) and [test fixtures](tests/agent/conftest.py). This path produces the initial report and trace. Use the running dashboard for the complete review workflow.

```powershell
python -m pip install -r agent/requirements-person3.txt httpx
# For a hosted diagnosis, set GROQ_API_KEY securely in this process first.
$env:RCA_MODEL_PROVIDER = "groq"
$env:RCA_MODEL_NAME = "openai/gpt-oss-20b"
$env:RCA_MODEL_API_KEY_ENV = "GROQ_API_KEY"
python -m agent.orchestrator --signal alert.json --bundle-dir bundle --trace reports/incident.jsonl
```

The standalone CLI defaults to a simulated provider without explicit configuration. The live dashboard requires Groq. Offline regression tests use controlled inputs and model fixtures. They measure code behavior separately from hosted model quality.

## Trust boundaries and reproducibility

- **Inputs.** Treat logs, commits, payloads and review questions as untrusted. Mask sensitive fields, bound excerpts and restrict tool paths. Never submit private data without authorization. Redaction is best effort.
- **Outputs.** The agent proposes changes only. No repair endpoint is exposed. Review actions write local decision metadata. The operator's lab harness alone creates controlled faults.
- **Models.** The standard deployment uses Groq `openai/gpt-oss-20b`. Extended drills default to `openai/gpt-oss-120b`. Default temperature is 0 and seed is 42. See [diagnosis prompts](agent/prompts.py) and [advice prompts](level2/advice/prompts.py). Provider updates, live inputs and quotas can change results.
- **Audit.** Inspect `output/integrated/<run_id>_trace.jsonl`, `<run_id>_approval_package.json` and `level2/<run_id>_level2_v<version>_approval_package.json` with its HTML counterpart. Count diagnosis usage once per run and advice once per version. `python -B -m level2.preflight` reports completed review usage. It is not a billing statement.
- **Attribution.** This project builds on the starter repository and uses [Prefect](https://github.com/PrefectHQ/prefect), [LangGraph](https://github.com/langchain-ai/langgraph), [PostgreSQL](https://www.postgresql.org/), [Docker](https://www.docker.com/), [Open-Meteo](https://open-meteo.com/), [Groq](https://groq.com/) and [OpenAI gpt-oss](https://github.com/openai/gpt-oss). Project-specific work integrates monitoring, deployment-aware diagnosis, evidence verification, controlled drills and versioned review. See the dependency manifests for additional libraries.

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
    A[Failure or abnormal metric] --> B[Detector and SQLite alert ledger]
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

- **Monitoring** polls roughly every three seconds, reads up to 180 recent records per database, checks Prefect states and deduplicates alerts by symptom. A finished failure or supported anomaly can trigger diagnosis. The latest scheduled run per city raises a warning after 10 minutes running, 15 minutes without a new start, or a source observation older than 30 minutes at ingestion. Warnings are separate from diagnosis. A worker that stops before recording a failure can require manual inspection.
- **Evidence** comes from a local read-only adapter, PostgreSQL views and the Prefect API. The agent has no lab controls. It does not need a remote MCP server.
- **Reasoning** uses Groq's OpenAI-compatible endpoint and `openai/gpt-oss-20b`. Selected signal fields, excerpts of masked operational evidence, timeline and hypotheses leave the machine. Use only data approved for external processing. Model calls consume account quota. Avoid sensitive content in logs.
- **Verification** checks evidence IDs, unsupported claims and deployment attribution. For column changes and missing fields, local cross-checks can replace the model draft with a precise finding derived from observed facts. Trace records the draft. Evidence score is a coverage heuristic. No automatic repair is executed.
- **Review** shows Overview, Trace graph, Evidence, Possible causes and Activity log. Check the provider on the individual report. Old reports retain their original model even after a restart. Download report exports JSON. Generated JSON, HTML, trace JSONL, SQLite memory and checkpoints stay in `output/integrated/`.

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

## How Git attribution works

**Did the deployed edit cause the failure?** The dashboard shows the result under **Overview → Git attribution** and **Trace graph**. Select the Git attribution card to inspect the supporting records. Earlier reports retain their original details.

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

**Test the verdict with real local commits.** Start Docker Desktop and use Python 3.10+ and Git on the host. From the repository root with the environment configured, run the startup command if stopped, then run one case.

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

Run the following after running `.\Start-Demo.ps1`. This sends four fresh Chennai requests through an on-demand Prefect flow. The operator controls the test environment. The investigator has no fault controls.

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
