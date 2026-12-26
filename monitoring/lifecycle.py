"""Project recorded alerts and healthy controls into incident history."""
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone
import json
import os

import psycopg
from psycopg.types.json import Jsonb


def observation(r, reports):
    rid = r["run_id"]
    lead = r.get("review_id", rid)
    report = reports.get(lead, {})
    signal = "task_failure" if r["status"] == "failed" else r.get("review_signal")
    reasons = sorted(r.get("issues", {}))
    kind = signal
    signature = None
    if signal == "task_failure":
        if r.get("sqlstate"):
            kind = "SQL " + r["sqlstate"]
            signature = [kind, r.get("sql_digest")]
        elif r.get("quality_signature"):
            kind = "validation failure"
            signature = [kind, r["quality_signature"]]
        elif (r.get("http_status") or 0) >= 400:
            kind = f"HTTP {r['http_status']}"
            signature = [kind]
        else:
            kind = report.get("failure_class") or signal
    elif signal:
        signature = [signal, reasons, sorted(f["field"] for f in r.get("value_alerts", []))]
    batch = r.get("volume") or {}
    group = r.get("group", {})
    return dict(run_id=rid, incident_id=lead if signal else None, environment=r["environment"],
                dataset=r.get("dataset_id","weather"), city=r["partition_key"], task=r["task"],
                started=r["started_at"].timestamp(), finished=r["finished_at"].timestamp(),
                kind=kind, signature=signature, issues=reasons,
                batch_issue=bool(r.get("volume_alert") or r.get("duplicates")),
                clean_batch=batch.get("status")=="normal" and not batch.get("missing")
                    and all(n==1 for n in batch.get("counts",{}).values()) and not signal,
                severity=group.get("severity") or report.get("severity") or "pending",
                review=report.get("status","pending"), evidence=report.get("evidence",[]),
                impact=report.get("impact"), false_alarm=bool(report.get("is_false_alarm")))


def project(events):
    """Recovery requires a later clean run per affected city or a clean batch."""
    healthy = defaultdict(list)
    groups = defaultdict(list)
    for e in sorted(events, key=lambda x:(x["finished"],x["run_id"])):
        scope = (e["environment"],e["dataset"])
        if e["incident_id"]:
            groups[e["incident_id"]].append(e)
        else:
            healthy[scope+(e["city"],)].append(e)
            if e["clean_batch"]:
                healthy[scope+(None,)].append(e)
    previous = {}
    incidents = []
    for lead, members in groups.items():
        first = members[0]
        scope = (first["environment"],first["dataset"])
        latest = {m["city"]:m for m in members}
        recovered = {}
        for city,m in latest.items():
            controls = healthy[scope+(None if m["batch_issue"] else city,)]
            start = bisect_right(controls,m["finished"],key=lambda x:x["finished"])
            control = next((c for c in controls[start:] if c["started"] > m["finished"]),None)
            if control:
                recovered[city] = dict(run_id=control["run_id"],at=control["finished"])
        closed = len(recovered)==len(latest)
        end = max(c["at"] for c in recovered.values()) if closed else None
        state = "recovered" if closed else "partial" if recovered else "open"
        key = json.dumps([scope,first["task"],sorted(latest),first["signature"]])
        prior = previous.get(key) if first["signature"] else None
        if prior and prior["end"] > first["finished"]:
            prior = None
        if first["false_alarm"]:
            state, end, recovered, prior = "false alarm", None, {}, None
        item = dict(id=lead,environment=scope[0],dataset=scope[1],kind=first["kind"],
                    status=state,opened=first["finished"],end=end, recovered=recovered,
                    cities=sorted(latest), runs=[e["run_id"] for e in members],
                    previous_id=prior["id"] if prior else None,
                    occurrence=prior["occurrence"]+1 if prior else 1,
                    severity=first["severity"],review=first["review"],evidence=first["evidence"],
                    impact=first["impact"],issues=first["issues"])
        if end and first["signature"]:
            previous[key]=item
        incidents.append(item)
    return incidents


def utc(stamp):
    return datetime.fromtimestamp(stamp,timezone.utc) if stamp is not None else None


class History:
    def __init__(self, root):
        self.root = root
        self.loaded = {}
        self.last = None
        self.items = []

    def sync(self, runs, available):
        for r in runs:
            key = r.get("review_id",r["run_id"])
            if key in available and key not in self.loaded:
                p = json.loads((self.root/(key+"_approval_package.json")).read_text(encoding="utf8"))
                self.loaded[key] = {k:p.get(k) for k in ("failure_class","status","severity","impact","is_false_alarm")}
                self.loaded[key]["evidence"] = [e["evidence_id"] for e in p.get("evidence",[])]
        records = [observation(r,self.loaded) for r in runs
                   if r.get("finished_at") and r["status"] in ("success","failed")]
        current = {r["run_id"]:r for r in records}
        if current == self.last:
            return self.items
        with psycopg.connect(host="history",user="history_writer",password=os.environ["HISTORY_WRITER"],
                             dbname="history",connect_timeout=4) as db:
            with db.cursor() as cur:
                cur.executemany("""INSERT INTO observations AS old VALUES (%s,%s)
                    ON CONFLICT(run_id) DO UPDATE SET detail=excluded.detail
                    WHERE old.detail IS DISTINCT FROM excluded.detail
                    AND (old.detail->>'incident_id' IS NULL OR excluded.detail->>'incident_id' IS NOT NULL)
                    AND NOT (old.detail->>'clean_batch'='true' AND excluded.detail->>'clean_batch'='false'
                             AND excluded.detail->>'incident_id' IS NULL)""",
                    [(k,Jsonb(v)) for k,v in current.items() if not self.last or self.last.get(k)!=v])
                items = project([row[0] for row in db.execute("SELECT detail FROM observations")])
                cur.executemany("""INSERT INTO incidents AS old VALUES (%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(incident_id) DO UPDATE SET recovered_at=excluded.recovered_at,
                    status=excluded.status,previous_id=excluded.previous_id,detail=excluded.detail
                    WHERE old.detail IS DISTINCT FROM excluded.detail""",
                    [(i["id"],i["environment"],utc(i["opened"]),utc(i["end"]),i["status"],
                      i["previous_id"],Jsonb(i)) for i in items])
        self.last = current
        self.items = items[::-1]
        return self.items
