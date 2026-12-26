"""Bounded read-only investigation tools for the two weather environments."""
import os
from datetime import datetime, timezone

import httpx
import psycopg
from psycopg.rows import dict_row

from adapters.runtime_source import application_frame
from adapters.git_tools import TOOLS, git_evidence
from adapters.evidence import _record, _empty


def connect(source):
    return psycopg.connect(host={"lab":"labdb","live":"postgres"}[source], dbname="platform",
        user="evidence_reader", password=os.environ[source.upper()+"_READER"],
        options="-c default_transaction_read_only=on -c statement_timeout=4000",
        connect_timeout=4, row_factory=dict_row, autocommit=True)


def rows(db, sql, *params):
    return db.execute(sql, params).fetchall()


class PlatformClient:
    platform_tools = True
    def __init__(self, source, run):
        self.source = source
        self.run = run
        self.frames = {}
        self.allowed = {run["run_id"]}

    async def call_tool(self, name, args):
        rid = args.get("run_id", self.run["run_id"])
        if rid not in self.allowed:
            return _empty("Run outside this investigation")
        records = []
        def add(kind, locator, payload, stamp=None, key=rid):
            records.append(_record(kind, key, stamp or self.run["finished_at"],
                                   self.source + "/" + locator, payload))
        with connect(self.source) as db:
            if name in TOOLS:
                result = rows(db, """SELECT r.*, (b.status='success' AND b.task='load'
                      AND b.partition_key=r.partition_key AND b.dataset_id=r.dataset_id
                      AND b.environment=r.environment AND b.repository=r.repository
                      AND b.finished_at<=r.started_at AND b.git_state='clean'
                      AND b.build_head=b.deployed_sha AND b.deployed_sha=r.base_sha) AS baseline_verified
                    FROM observability.deployment_history r
                    LEFT JOIN observability.deployment_history b ON b.run_id=r.baseline_run_id
                    WHERE r.run_id=%s""", rid)
                if not result:
                    return _empty("Missing deployment history")
                row = result[0]
                try:
                    kind, payload = git_evidence(name, args, row, self.source, frame=self.frames.get(rid))
                except (KeyError, TypeError, OSError, ValueError, IndexError, RecursionError, SyntaxError):
                    return _empty("Missing verified deployment, snapshot or permitted Git target")
                add(kind, "git/"+rid+"/"+name, payload, row["started_at"])
            elif name == "get_pipeline_runs":
                history = rows(db, """SELECT b.run_id,b.status,b.finished_at
                    FROM observability.deployment_history r
                    JOIN observability.deployment_history b ON b.run_id=r.baseline_run_id
                    WHERE r.run_id=%s AND b.partition_key=r.partition_key
                    AND b.dataset_id=r.dataset_id AND b.repository=r.repository
                    AND b.environment=r.environment AND b.status='success'
                    AND b.task='load' AND b.finished_at<=r.started_at""", rid)
                for h in history:
                    self.allowed.add(h["run_id"])
                    add("pipeline_runs","run/"+h["run_id"],dict(run_id=h["run_id"],status=h["status"]),h["finished_at"],h["run_id"])
            elif name == "get_task_logs":
                async with httpx.AsyncClient(timeout=6) as client:
                    resp = await client.post(os.environ["PREFECT_API_URL"]+"/logs/filter",
                        json={"logs":{"flow_run_id":{"any_":[rid]}},"limit":80,"sort":"TIMESTAMP_ASC"})
                    resp.raise_for_status()
                    logs = [l for l in resp.json() if l.get("flow_run_id")==rid]
                if logs:
                    self.frames[rid] = application_frame(logs)
                    text = "\n".join(l["message"][:500] for l in logs if l.get("level",0)>=40
                        or any(s in l["message"] for s in ("Attempt ", "duration_ms=", "schema version", "rejected", "Finished in state")))[:4000]
                    add("prefect_logs", "prefect/flow_runs/"+rid,
                        dict(task=args["task"],status=self.run["status"] if rid==self.run["run_id"] else "success",
                             log_text=text,application_frame=self.frames[rid],log_ids=[l["id"] for l in logs]),logs[-1]["timestamp"])
            elif name == "get_raw_response":
                for p in rows(db, """SELECT w.*,r.http_status FROM observability.weather_evidence w
                    JOIN observability.run_evidence r USING(request_id,run_id)
                    WHERE w.run_id=%s ORDER BY w.received_at DESC LIMIT 1""", rid):
                    if p["response"] is not None:
                        add("raw_api_response","request/"+p["request_id"],
                            dict(checks={k:self.run[k] for k in ("issues","timing","duplicates") if k in self.run}
                                   if rid == self.run["run_id"] else None,
                                   value_alerts=self.run.get("value_alerts") if rid == self.run["run_id"] else None,
                                   volume=self.run.get("volume") if rid == self.run["run_id"] else None,
                                   freshness={k:self.run[k] for k in ("observed_at","source_age_seconds","freshness_limit_seconds")}
                                   if rid == self.run["run_id"] and self.run.get("stale") else None,
                                   http_status=p["http_status"],body=p["response"],validation_copy=p["validation_copy"]),p["received_at"])
            elif name == "get_schema_history":
                for h in rows(db,"""SELECT version_id,recorded_at,relation_name,columns_json
                    FROM observability.schema_history WHERE recorded_at<=%s ORDER BY version_id DESC LIMIT 2""", self.run["finished_at"]):
                    add("schema_history","schema/"+str(h["version_id"]),
                        dict(version=h["version_id"],relation=h["relation_name"],columns=h["columns_json"]),h["recorded_at"])
            elif name == "get_quality_results":
                for q in rows(db,"SELECT * FROM observability.quality_evidence WHERE run_id=%s ORDER BY checked_at DESC LIMIT 1",rid):
                    add("quality_checks","check/"+str(q["check_id"]),
                        dict(outcome=q["outcome"],errors=q["errors"],test_copy=q["test_copy"]),q["checked_at"])
            elif name == "get_sql_errors" and self.source=="lab":
                for e in rows(db,"SELECT * FROM observability.lab_events WHERE run_id=%s AND sqlstate IS NOT NULL", rid):
                    add("sql_errors","sql/"+rid,dict(sqlstate=e["sqlstate"],message=e["message"],version=e["schema_version"]),e["recorded_at"])
            elif name == "get_metrics":
                for m in rows(db,"SELECT * FROM observability.metrics WHERE run_id=%s LIMIT 5",rid):
                    add("metrics","task/"+str(m["task_id"]),{k:m[k] for k in ("stage","outcome","duration_ms","retries","changed_rows","error_type")},m["finished_at"])
        return {"records":records,"missing_reason":None} if records else _empty("No accessible records for this tool")
