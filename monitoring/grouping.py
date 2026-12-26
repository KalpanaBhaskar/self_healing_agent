"""Conservative monitoring-side correlation, before the model queue."""
from contextlib import closing
import hashlib
import json
import sqlite3


def match(row):
    """Return only comparable evidence. Unknown causes stay independent."""
    scope = [row["environment"], row.get("dataset_id", "weather"), row["task"], row.get("deployed_sha")]
    if not row.get("deployed_sha"):
        return None
    if row["status"] == "failed" and row.get("sqlstate") and row.get("schema_version") and row.get("sql_digest"):
        return scope + ["sql", row["schema_version"], row["sqlstate"], row["sql_digest"]], (
            f"Same SQLSTATE {row['sqlstate']}, database error, schema version {row['schema_version']} and deployed revision.")
    # Other signals require a matching partition. A shared symptom alone is insufficient.
    scope.append(row["partition_key"])
    if row["status"] == "failed" and row.get("quality_signature"):
        return scope + ["quality", row.get("schema_version"), row["quality_signature"]], (
            "Same partition, validation rules and fields, schema and deployed revision.")
    if row.get("review_signal") in ("stale_data", "value_anomaly") and row.get("observed_at"):
        return scope + [row["review_signal"], row["observed_at"], row.get("value_alerts")], (
            "Same partition, observation timestamp, anomaly and deployed revision.")
    return None


def correlate(runs, path, existing, window=600):
    """Keep assignments stable across polls and restarts. Never overwrite a prior report."""
    visible = {r["run_id"] for r in runs}
    active = {}
    groups = {}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS membership (
            run_id TEXT PRIMARY KEY, leader TEXT NOT NULL, fingerprint TEXT NOT NULL,
            ts REAL NOT NULL, member TEXT NOT NULL, reason TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS by_leader ON membership(leader)")
        for row in sorted(runs, key=lambda r:(r.get("finished_at") or r["started_at"], r["run_id"])):
            rid = row["run_id"]
            part = row["partition_key"]
            if not row.get("finished_at"):
                continue
            if row["status"] == "success" and not row.get("review_signal"):
                active = {k:v for k,v in active.items() if part not in v[2]}
                continue
            stamp = row["finished_at"].timestamp()
            saved = db.execute("SELECT leader,fingerprint,reason FROM membership WHERE run_id=?", (rid,)).fetchone()
            if saved:
                lead, key, reason = saved
            else:
                evidence = match(row)
                if not evidence or rid in existing:
                    continue
                fields, reason = evidence
                key = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
                prior = active.get(key)
                lead = prior[0] if prior and 0 <= stamp-prior[1] <= window else rid
                member = dict(run_id=rid, partition=part, task=row["task"],
                              finished_at=row["finished_at"].isoformat(), signal=row.get("review_signal") or "task_failure",
                              sqlstate=row.get("sqlstate"), schema_version=row.get("schema_version"),
                              deployed_sha=row.get("deployed_sha"), sla_breach=bool(row.get("stale") or row.get("timing")))
                db.execute("INSERT INTO membership VALUES (?,?,?,?,?,?)",
                           (rid,lead,key,stamp,json.dumps(member),reason))
            if lead == rid:
                active[key] = (lead,stamp,{part})
            elif key in active and active[key][0] == lead:
                active[key][2].add(part)
            if lead not in visible and lead not in existing:
                continue
            if lead != rid or lead in existing:
                groups[lead] = reason
            row["review_id"] = lead
        summaries = {}
        for lead, reason in groups.items():
            members = [json.loads(m) for m, in db.execute(
                "SELECT member FROM membership WHERE leader=? ORDER BY ts,run_id", (lead,))]
            if len(members) < 2:
                continue
            spread = len({m["partition"] for m in members})
            breached = any(m["sla_breach"] for m in members)
            lab = runs[0]["environment"] == "lab"
            severity = "low" if lab else "high" if spread >= 3 or breached else "medium"
            summaries[lead] = dict(incident_id=lead, members=members, reason=reason,
                severity=severity, partitions=spread, sla_breached=breached,
                severity_reason="Isolated lab. No live consumers affected." if lab else
                f"{spread} affected partition(s). Measured freshness or duration breach: {breached}.",
                window_seconds=window)
        for row in runs:
            if row.get("review_id") in summaries:
                row["group"] = summaries[row["review_id"]]
        return summaries
