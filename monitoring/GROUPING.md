# Tasks 3 and 4 • Related alerts and the operator lab

With Docker Desktop and the demo running, open Weather Lab at http://127.0.0.1:8501. Expand Failure Lab, choose a scenario and copy its command into PowerShell in the repository root. Running the launcher without arguments lists all 20 options. Only the operator scripts trigger tests. The dashboard and reviewer have read-only access to the systems being investigated.

~~~powershell
.\Run-FailureLab.ps1
.\Run-FailureLab.ps1 -Case mixed
~~~

## What the mixed case proves

1. The operator changes a column in the lab database. Three concurrent Prefect flows attempt loads in different cities. Each hits the same PostgreSQL error.
2. While the changed schema is still present, a separate run receives a validation copy with a missing field. This run stops before the SQL insert.
3. The script restores the lab in a finally block and runs a healthy check. Expected red Prefect failures remain visible. If a machine shutdown interrupts cleanup, use `.\tests\platform\run-lab.ps1 -Case restore` before further tests.
4. PASS grouping checks the assignment of the four runs. Groq reports can follow later. Open a Linked row, then choose the city labelled Report. Inspect the trace and download the JSON. The independent validation failure has its own report. A successful final load is a scripted control, not an agent repair.

## Correlation policy

The default GROUP_WINDOW_SECONDS is 600 from the first completed alert. Matching requires the same environment, dataset, task and known deployed revision. Lab SQL failures also require the same SQLSTATE, message fingerprint and schema version. Validation failures require the same partition and matching field/rule pairs. Repeat stale or anomalous readings require matching observation evidence in the same partition. Healthy observations for an affected partition end the matching window. Unmatched or ambiguous signals remain independent. Other signal types do not merge solely because they happened around the same time.

The first run owns the investigation. Other runs retain separate Prefect details and alert files. The monitor keeps membership in output/integrated/{lab,live}-groups.sqlite3 to survive restarts. The latest group and per-run references appear in the dashboard and downloaded report under incident_group. The original model report and trace cover the representative run. Linked runs are correlated by the monitor. No saved diagnosis is silently rewritten.

Grouped severity is a triage estimate. Lab groups remain low. Live groups are high for a measured timing or freshness breach or three or more affected partitions, otherwise medium. This does not establish business losses. Full lifecycle tracking and business impact analysis are separate work.

The lab catalog also includes source, batch and Git scenarios. Each run can consume Groq quota. The mixed scenario exercises only the database and validation classes. For other cases see [volume](VOLUME.md), [silent failures](SILENT.md) and the [Git lab](../README.md).
