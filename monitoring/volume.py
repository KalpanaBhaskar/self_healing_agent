"""Measure accepted records at batch close, independent of database upserts."""
import json
from collections import Counter
from monitoring.silent import duplicates
from datetime import timedelta


def measure(members, partitions):
    accepted = [r for r in members if r["status"] == "success" and r.get("accepted_rows") is not None]
    if not accepted:
        return
    counts = Counter()
    for row in accepted:
        counts[row["partition_key"]] += row["accepted_rows"]
    expected, actual = len(partitions), sum(counts.values())
    status = "drop" if actual < expected else "spike" if actual > expected else "normal"
    anchor = next((r for r in reversed(accepted) if not r.get("stale")), accepted[-1])
    repeated = duplicates(accepted)
    if repeated:
        anchor["duplicates"] = repeated
    anchor["volume"] = dict(status=status, expected=expected, actual=actual,
        missing=sorted(set(partitions)-{p for p,n in counts.items() if n}),
        counts=dict(counts), run_ids=[r["run_id"] for r in members])
    anchor["volume_alert"] = status != "normal"


def lab_batches(runs, folder, partitions):
    index = {r["run_id"]:r for r in runs}
    for rid in index:
        path = folder / (rid+".json")
        if not path.is_file():
            continue
        try:
            ids = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if (isinstance(ids, list) and ids and ids[-1] == rid
                and all(isinstance(i, str) and i in index for i in ids)
                and len(set(ids)) == len(ids)):
            measure([index[i] for i in ids], partitions)


def scheduled_batches(runs, partitions, now, since):
    # City deployments are scheduled together, with small clock offsets.
    # Exclude pre-monitor history and partially visible oldest batches.
    eligible = sorted((r for r in runs if r.get("scheduled_at") and r["scheduled_at"] >= since),
                      key=lambda r:(r["scheduled_at"],r["run_id"]))
    batches = []
    for r in eligible:
        if not batches or r["scheduled_at"] - batches[-1][0]["scheduled_at"] >= timedelta(seconds=60):
            batches.append([])
        batches[-1].append(r)
    for batch in batches:
        start = batch[0]["scheduled_at"]
        deadline = start + timedelta(seconds=120)
        if now < deadline or (len(runs) >= 180 and batch is batches[0]):
            continue
        ready = [r for r in batch if r.get("finished_at") and r["finished_at"] <= deadline]
        measure(ready, partitions)
