# Task 2B • Batch volume

A weather batch expects one accepted reading for each entry in data_platform/datasets/cities.json. Count accepted_rows from the PostgreSQL process metrics. Both loaded and unchanged readings count. A duplicate delivery can therefore raise a volume spike even if the destination upsert prevents a duplicate row.

Scheduled monitoring starts with the first reviewer startup that creates output/integrated/volume-start. Runs scheduled less than 60 seconds from the first member are grouped. The check waits 120 seconds from that first scheduled time and counts successful loads finished by the deadline. A later delivery does not change the original deadline result. Manual runs on the live deployment can affect counts. The dashboard uses a bounded recent history and skips the oldest potentially incomplete window.

## Weather Lab

From the repository root with Docker and the reviewer running, execute one case at a time.

~~~powershell
.\Run-VolumeLab.ps1 -Case normal
.\Run-VolumeLab.ps1 -Case drop
.\Run-VolumeLab.ps1 -Case spike
~~~

The lab uses real API calls and Prefect flows in a separate database. Normal requests each city once. Drop omits the last two cities. Spike requests the first city twice. The script saves only the member run IDs under output/integrated/volume-batches. The reviewer independently counts their accepted readings in PostgreSQL. A closed lab batch is ready immediately.

PASS verifies the count classification. Select the printed ID under Weather Lab. Open Overview to inspect counts, then Trace graph for anomalies. For a normal batch, expect the volume check and no volume report. Groq reviews abnormal batches. The alert identifies a discrepancy, not the reason for it.

## Boundaries

The dashboard attaches the summary to one successful member, preferring a non-stale reading. With no successful member there is no volume report. Existing schedule and failure monitoring cover those cases. This check compares total volume only. A duplicate that replaces a missing city can leave the total normal. The current connector expects one observation per partition. Other datasets need their own expected count and accepted-row telemetry.
