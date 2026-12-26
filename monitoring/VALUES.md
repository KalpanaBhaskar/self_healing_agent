# Task 2C · Value anomalies

The live reviewer checks successful scheduled and lab observations after loading. The original validation path still handles invalid types and failed contracts. Detection is deterministic. Groq investigates flagged observations. A breached rule establishes an unusual reading, not the cause.

## Run the demonstration

With the demo stack running, use PowerShell from the repository root.

~~~powershell
.\tests\platform\run-lab.ps1 -Case value
.\tests\platform\run-lab.ps1 -Case healthy
~~~

The value case serves a local copy of a Chennai response with temperature set to 3500 °C and its own timestamp. It remains in the isolated lab database. PASS verifies ingestion. Select the first printed run ID in Weather Lab and open Overview, supporting evidence and Trace graph. The healthy command uses the real API and does not erase the test reading.

## Rules and limitations

Edit monitoring/value_rules.json and run .\Start-Demo.ps1 -ReviewOnly to change the review rules. These are demonstration thresholds, not official meteorological limits. Bounds are inclusive. The weather connector provides Celsius, km/h and mm. Humidity already has a hard 0–100 percent validation check.

For temperature the optional max_shift check compares a fresh reading to the median of up to 12 earlier distinct observation timestamps for that city within six hours. It needs at least five samples. Repeated timestamps count once. Stale and out-of-range values are excluded from the baseline. A change greater than 12 °C triggers review by default. The baseline is limited to the monitor's recent 180 attempt rows per environment. If too few samples are available only range checking applies.

One report is stored per run. Re-evaluating recent readings with different rules can change badges but does not regenerate saved reports. The reviewer never corrects or deletes the reading.
