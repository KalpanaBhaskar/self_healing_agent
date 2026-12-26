# Tasks 2D–2F • Successful runs with abnormal results

Run from the repository root while the Docker demo and Groq reviewer are running. These operator scripts use Weather Lab. They do not change the scheduled database. A lab PASS verifies detection. Allow the reviewer time to generate a report, then select the printed run ID under Weather Lab.

| PowerShell command | What to check |
| --- | --- |
| `.\Run-VolumeLab.ps1 -Case duplicate` | Five accepted readings, but Chennai replaces Delhi. Inspect the two run IDs and observation time. |
| `.\tests\platform\run-lab.ps1 -Case slow` | The local replay waits seven seconds before responding successfully. Compare elapsed time and HTTP duration. |
| `.\tests\platform\run-lab.ps1 -Case combined` | The same delay plus a 25-minute-old reading of 3500 °C. Look for all three checks in one review. |
| `.\tests\platform\run-lab.ps1 -Case healthy` | Real upstream control. No alert expected if the response is timely and normal. |

## Interpretation

**Duplicate delivery** requires matching partition, observation instant and measurement values on separate accepted runs in the same closed batch. Unchanged readings in later batches are normal. A correction at the same timestamp with different values is not an exact duplicate. The PostgreSQL upsert can prevent duplicate stored rows even when a delivery repeats. See [batch boundaries](VOLUME.md).

**Slow load** uses the recorded finish time minus start time, including the fetch and load. This excludes Prefect queue time and investigation time. The default warning threshold is strictly over six seconds. Set LOAD_LIMIT_SECONDS in the shell and rebuild with Start-Demo.ps1 -ReviewOnly to tune it. The demo assumes default thresholds. Failed runs retain failure handling. Existing schedule warnings handle long-running tasks.

**Multiple alerts** means two or more checks were present when one successful run was investigated. The monitor uses one review per run. The checks are deterministic and the reviewer requests Groq analysis. The dashboard shows each measured problem. It does not infer a specific outage or cause from timing alone. A later batch check may update the dashboard after a report was saved. Previously saved reports are not regenerated. Cross-run incident grouping remains a separate task.

Threshold and test references: [freshness](FRESHNESS.md), [values](VALUES.md), [volume](VOLUME.md).
