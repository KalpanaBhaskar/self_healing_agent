# Level 2 demo and validation

## Before recording

From the repository root in PowerShell, start Docker Desktop. If the services are stopped, run `./Start-Demo.ps1` with the local environment configured as described in the [README](README.md). Start the stack ahead of time so the five-minute schedule has time to populate.

Run `python -B -m level2.preflight` to check saved JSON, HTML, trace availability, return links, usage and dashboard health. It uses no model quota. It needs at least one completed review. On a fresh checkout, run the lab below first. Wait for pending requests before recording. Resolve monitor warnings and inspect any inconclusive verification notes. The check verifies recorded artifacts, not current Groq availability.

Run `./Check-Level2.ps1` separately for regression testing. It runs the Git tests on the host and other tests in Docker with an isolated, temporary PostgreSQL instance. Image builds may download dependencies. Tests do not require Groq credentials. They never inject failures into your weather databases.

## Four-minute walkthrough

| Time | Show | Explain |
| --- | --- | --- |
| 0:00–0:30 | [Dashboard](http://127.0.0.1:8501) and [Prefect](http://127.0.0.1:4200) | Prefect schedules five city pipelines. The reviewer checks recorded runs, groups related alerts and investigates failures. Show the latest timestamp and identify Weather Lab as an isolated environment. |
| 0:30–1:15 | Weather Lab, failed run, Trace graph | Follow one failure from the alert through task logs to the baseline response and deployed code. Open one evidence record and show the precise field or line. |
| 1:15–2:00 | Level 2 review, summary and expandable details | Show which components were affected, how observed impact differs from possible impact, and the proposed correction. Expand risk, validation, rollback and citations. Nothing has been applied. |
| 2:00–3:00 | Human review and version links | On an undecided package enter a reviewer name, reason and question. Select **Request more investigation**. Show the saved question and answer in the next version and switch back to the original. Explain that reassessment uses the same evidence. |
| 3:00–3:35 | A second, uncertain incident | Show what the system cannot establish. For instance a missing observation can establish a volume drop without establishing who caused it. Show what evidence the agent requests. |
| 3:35–4:00 | History, JSON and HTML exports | Show the decision log, read-only status and model usage. The reviewer can approve or reject a proposal. The pipeline never executes a proposed change. |

## Fresh run or saved replay

Run `./Run-FailureLab.ps1 -Case lookup` and copy the failed run ID. Select that ID in Weather Lab. New reports queue automatically. For older reports, **Generate review** consumes Groq quota. A busy model may take minutes. If a rate limit persists, wait and use the retry button. Use a completed run for a short recording and identify it as a replay.

For the lookup example ask, "Which field was present in both API responses, and what did the deployed code try to read?" Compare the response with the payload evidence. An unchanged API field and an incompatible deployed lookup support blaming the code. A nearby commit alone does not.

The latest page is `/review/{run_id}`. Use `/review/{run_id}/v/1` and `/review/{run_id}/v/2` for a previous follow-up. History is at `/api/review/{run_id}/history`. Each version accepts one decision. Repeating the lab creates another run. Matching signals can share an investigation within the ten-minute grouping window. Do not delete decisions to reset a demo.

## What the tests establish

All nine rows use offline incident evidence in `tests/agent/test_rca_agent.py`. The tests verify the classification, then pass the result through impact analysis, recommendation validation, JSON and HTML generation and a read-only rejection in a temporary log. The model response in these tests is a fixture. It checks the handoff, not live recommendation quality. Production requires Groq. Lab commands are possible demonstrations, not guaranteed classifications.

| Problem statement class | Offline incident | Additional demonstration |
| --- | --- | --- |
| Pipeline failure | Lost worker heartbeat | Inspect pipeline health and task logs |
| Schema or contract change | Missing database column | `-Case schema` |
| SQL or transformation error | Invalid SQL with baseline | `-Case sql` |
| GCP degradation or misconfiguration | BigQuery quota signal with missing cloud logs | Offline only. Do not claim a confirmed cloud outage. |
| Authentication, permissions or connectivity | Denied table permission | Disposable PostgreSQL permission test |
| Infrastructure or configuration change | Refused connection with missing deployment data | `-Case config` changes a lab field setting |
| API or dependency failure | Failed upstream request | `-Case upstream` uses a local HTTP 503 |
| Data quality or unexpected source | Missing required field | `-Case quality` or `-Case drop` |
| Application code defect | Wrong Python field lookup | `-Case lookup` or `-Case multi` |

## Usage and submission

The preflight totals include completed Level 2 packages only. It counts the original diagnosis once per run and advice once per version. Failed requests, unrelated runs and standalone tests are outside these totals. Use the provider console for billing. Record the actual model, prompt versions, seed, tokens, tools and duration from the exported JSON. Identify Groq and Open-Meteo as external services. Do not show secrets, local environment files or sensitive evidence in the recording.

Keep the matching trace (`output/integrated/{run_id}_trace.jsonl`) with each JSON and HTML pair from `output/integrated/level2/`. Preserve the separate decision history. Check redaction before sharing. For the final submission also prepare the design document (up to four pages), usage declaration and recording required by the organizers.
