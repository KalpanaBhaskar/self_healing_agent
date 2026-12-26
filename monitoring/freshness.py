"""Measure age at receipt. Historical rows never age while waiting for review."""
from datetime import datetime, timezone


def assess(row, limit):
    if row["status"] != "success":
        return
    observed = row.get("observed_at")
    received = row.get("received_at")
    try:
        stamp = datetime.fromisoformat(str(observed).replace("Z", "+00:00"))
        if stamp.tzinfo is None:  # weather connector requests UTC
            stamp = stamp.replace(tzinfo=timezone.utc)
        age = round((received - stamp).total_seconds(), 3)
    except (ValueError, TypeError):
        return
    row.update(source_age_seconds=age, freshness_limit_seconds=limit,
               stale=age > limit, observed_at=stamp.isoformat())
