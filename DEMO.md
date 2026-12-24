# Record the Level 1 demo

**Suggested length: 2–3 minutes.** This is a suggested run order, not an organizer time limit. The evidence and timings are generated on your machine.

## Prepare before recording

1. Use Docker Desktop with Linux containers. From this branch in PowerShell run `.\Start-Demo.ps1`. Keep the laptop awake and connected. On a fresh machine allow time for image downloads and at least one complete five-minute schedule.
2. Run `.\Check-Demo.ps1 -Rehearse -RequireGroq`. This deliberately creates two real failures in the isolated lab between healthy runs. Expect two red Prefect runs, four passing lab checks and a final PASS. If Open-Meteo fails, inspect the live HTTP status and retry later. Do not describe an API outage as an injected schema issue.
3. Open [Current](http://127.0.0.1:8501), [Prefect](http://127.0.0.1:4200) and a PowerShell window in the repo. Use 90–100% browser zoom and hide personal tabs, notifications and credentials. Record the browser and terminal area with the Windows Snipping Tool screen recorder. No microphone is needed unless you want narration.
4. Check the latest city times. A green run from yesterday is not proof the scheduler is active. Keep the lab tab selected. Verify that the report itself says groq and shows a fresh timestamp. Older simulated reports are historical only. Leave time for rate limits between cases. The dashboard refreshes every few seconds.

## Shot list

| Time | Show | Suggested narration |
|---|---|---|
| 0:00–0:20 | Five city cards, Scheduled tab, Prefect deployments | “Prefect runs the same pipeline for five cities. The original API response and task history are stored separately from processed readings.” |
| 0:20–0:45 | Click Weather Lab. In PowerShell run `.\tests\platform\run-lab.ps1 -Case schema`. Return to the dashboard. | “I’m introducing a controlled change in an isolated database. The investigator gets a failure signal and has no permission to fix the database.” |
| 0:45–1:15 | Select the newest failed run if needed. Click Present. Open Overview, then Evidence. Expand the SQL error and both schema snapshots. | “The API responded successfully. The database rejected a column the loader still expected. Comparing two schema snapshots shows which column changed.” |
| 1:15–1:40 | Show Hypotheses and Trace. Expand one tool event. | “The LangGraph workflow uses Groq for classification and diagnosis and read-only evidence tools. The score is a coverage heuristic. Here are the alternatives and the actual evidence retrieved.” |
| 1:40–2:10 | Run `.\tests\platform\run-lab.ps1 -Case quality`. Show the newest failed run and expand the incident raw API evidence. | “The original weather response contained humidity. The validation copy lost that field. The pipeline rejected the copy before loading it.” |
| 2:10–2:35 | Click Download report. Run `.\tests\platform\run-lab.ps1 -Case healthy` and select the newest successful row. | “The operator restored the test condition. The healthy run confirms recovery. The investigation stops at diagnosis.” |

**What the recording proves:** scheduled ingestion, two controlled failures, automatic detection of failed database runs, on-demand evidence retrieval, structured diagnosis and read-only review. The red Failed badge describes the pipeline. Cause confirmed describes the diagnostic conclusion. Groq provides the model. Local checks corroborate the finding. The agent never applies a repair.

## If something goes wrong

- Run `.\Check-Demo.ps1` for a read-only check. Use `docker compose --env-file data_platform/.env -f compose.review.yaml logs --tail 40 review` for the reviewer.
- If a lab command was interrupted, run `.\tests\platform\run-lab.ps1 -Case restore`. Run a healthy case before recording again.
- Reports persist in `output/integrated/`. For a fresh recording, trigger a new run. An old report is historical evidence.
- To stop, run `docker compose --env-file data_platform/.env -f compose.review.yaml stop`, then `docker compose -f data_platform/compose.yaml --profile "*" stop`. Keep the volumes and local credentials.
