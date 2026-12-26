"""Successful loads can still violate one or more monitoring rules."""
from monitoring.values import describe


def duplicates(accepted):
    seen = {}
    for row in accepted:
        if not row.get("observed_at") or not row.get("reading") or not row.get("accepted_rows"):
            continue
        # The weather evidence view exposes only flat, validated measurements.
        values = tuple(sorted((k,v) for k,v in row["reading"].items() if k != "time"))
        if not values:
            continue
        key = (row["partition_key"], row["observed_at"], values)
        seen.setdefault(key, []).append(row["run_id"])
    return [dict(partition=city, observed_at=stamp, measurements=dict(fields), run_ids=ids)
            for (city, stamp, fields), ids in seen.items() if len(ids) > 1]


def summarize(row, limit):
    if row.get("status") != "success" or not row.get("finished_at"):
        return
    elapsed = (row["finished_at"] - row["started_at"]).total_seconds()
    row["elapsed_seconds"] = round(elapsed, 3)
    issues = {}
    if row.get("duplicates"):
        issues["duplicate_delivery"] = " ".join(
            f"{d['partition']} delivered the same observation {len(d['run_ids'])} times "
            f"in this batch ({d['observed_at']})." for d in row["duplicates"])
    if elapsed > limit:
        issues["slow_run"] = f"The load took {elapsed:.3f} seconds. The limit is {limit:g} seconds."
        row["timing"] = dict(elapsed_seconds=elapsed, limit_seconds=limit,
                             http_ms=row.get("duration_ms"), started_at=row["started_at"].isoformat(),
                             finished_at=row["finished_at"].isoformat())
    if row.get("stale"):
        issues["stale_data"] = (f"The observation was {row['source_age_seconds']/60:.2f} minutes old "
                                f"at receipt. The limit is {row['freshness_limit_seconds']/60:g} minutes.")
    if row.get("value_alerts"):
        issues["value_anomaly"] = " ".join(map(describe, row["value_alerts"]))
    if row.get("volume_alert"):
        v = row["volume"]
        issues["volume_anomaly"] = f"The batch accepted {v['actual']} observations, expected {v['expected']}."
    if issues:
        row["issues"] = issues
        row["review_signal"] = "silent_failure" if len(issues) > 1 else next(iter(issues))
