# Task 2A · Freshness at ingestion

The live reviewer checks successful scheduled and Weather Lab loads. It subtracts the observation timestamp from PostgreSQL's receipt time. Both are interpreted in UTC for Open-Meteo. An old run does not turn stale just because someone opens it later.

The default warning threshold is **strictly over 20 minutes**. The weather validator rejects observations older than 30 minutes separately. Failed validations keep their original failure signal. Schedule lateness is independent of observation age.

Run from the repository root with the demo running.

```powershell
.\tests\platform\run-lab.ps1 -Case stale
.\tests\platform\run-lab.ps1 -Case healthy
```

The first case serves a copy of the Chennai response on loopback with the timestamp moved to 25 minutes before receipt. It writes a lab reading. The second uses the real source. Both should complete if the service is healthy. The stale case's PASS checks ingestion. Verify the separate review in Weather Lab by choosing the matching run ID and opening Overview and Trace graph. Each new stale run can consume Groq quota.

To change the warning threshold for both environments, set $env:FRESHNESS_SLA_MINUTES in PowerShell to a positive integer and run .\Start-Demo.ps1 -ReviewOnly. Use 20 for the demo. Changing the threshold re-evaluates recent runs and can trigger new investigations. Existing saved reports retain the evidence from their original review.

The original timestamps are persisted in PostgreSQL. Use a lab database query to verify the age.

```sql
SELECT run_id, received_at, response->'current'->>'time' AS observation_utc,
       received_at - ((response->'current'->>'time')::timestamp AT TIME ZONE 'UTC') AS age
FROM observability.weather_evidence
ORDER BY received_at DESC LIMIT 5;
```

The live reviewer reads the latest 180 attempt rows per environment. It skips missing or invalid timestamps. This is a per-run check. Grouping separate runs into one ongoing incident belongs to Task 3.
