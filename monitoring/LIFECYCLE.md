# Task 5 • Incident history

Start with Start-Demo.ps1. The reviewer stores its own monitoring records in a separate PostgreSQL service named history with a private Docker network and persistent history_data volume. No host port is required. Keep the generated history credentials in the ignored data_platform/.env alongside the existing local credentials. The evidence connections to lab and scheduled PostgreSQL remain read-only.

## Inspect an incident

In Weather Lab or Scheduled, expand Incident history. Each entry uses the representative run ID from grouping. Open it for the affected partitions, first alert time, elapsed time, follow-up run IDs, severity, review outcome, impact and evidence references. Inspect run opens the current run when still available. Diagnosis and recovery are separate.

- Open means no clean follow-up has been seen.
- Partial means some affected cities have a clean follow-up.
- Recovered means all affected cities have later successful runs without alerts. Volume and duplicate incidents require a complete clean batch. Duration ends at the last required follow-up.
- False alarms do not require recovery.
- Recurrence means the same monitored symptom returned after a recovery. The link uses environment, dataset, task, affected partitions and observed failure attributes. It does not establish an identical underlying cause.

## Example

Run .\Run-FailureLab.ps1 -Case mixed from the repository root. The final Chennai load covers Chennai only. The shared three-city SQL incident remains partial. Run .\Run-FailureLab.ps1 -Case normal for a full healthy batch. After the next refresh, check each city's recovery timestamp. Repeat the mixed case to see the previous incident link.

History is a projection of observed runs. Initial startup imports the dashboard's recent window of up to 180 attempts per environment. Records already persisted survive restarts. An outage spanning more than this window can leave gaps. A clean run shows service recovery in that environment. It does not prove a specific commit was fixed or deployed. No remediation is performed.
