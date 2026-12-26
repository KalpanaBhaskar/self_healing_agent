"""Advisories are separate from failure reports, so a late run can still recover."""
from datetime import datetime, timezone

from monitoring.detector import parse_time


def warnings_for_schedule(runs, now=None):
    now = now or datetime.now(timezone.utc)
    seen = set()
    warnings = []
    for row in runs:  # newest first
        city = row["partition_key"]
        if row["environment"] != "live" or city in seen:
            continue
        seen.add(city)
        start = parse_time(row.get("started_at"))
        if start and (now - start).total_seconds() > 900:
            warnings.append(f"{city}: schedule stale")
        elif row["status"] == "running" and start and (now - start).total_seconds() > 600:
            warnings.append(f"{city}: running over 10 min")
        if "stale" not in row and float(row.get("source_age_seconds") or 0) > 1800:
            warnings.append(f"{city}: observation over 30 min old at ingestion")
    return warnings
