"""Local read-only dashboard and independent poller for scheduled and lab runs."""
import asyncio
import json
import logging
import mimetypes
import time
import os
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from adapters.platform import connect, rows, PlatformClient
from agent.config import AgentConfig, ModelConfig
from agent.orchestrator import run_incident_agent
from dashboard.reviews import Reviews, ReviewRoutes, ROUTE
from dashboard.compat import compatible
from dashboard.report_loader import load_incident_bundle
from main import write_html_report
from monitoring.grouping import correlate
from monitoring.lifecycle import History
from level2.platform import context
from monitoring.health import warnings_for_schedule
from monitoring.detector import AlertWriter, detect, DetectorConfig
from monitoring.freshness import assess
from monitoring.values import assess_values
from monitoring.silent import summarize
from monitoring.volume import lab_batches, scheduled_batches

GROUP_SECONDS = int(os.getenv("GROUP_WINDOW_SECONDS", "600"))
if GROUP_SECONDS < 1:
    raise ValueError("GROUP_WINDOW_SECONDS must be positive")
SLA = int(os.getenv("FRESHNESS_SLA_MINUTES", "20"))
if SLA <= 0:
    raise ValueError("FRESHNESS_SLA_MINUTES must be positive")
CONFIG = DetectorConfig(source_stale_seconds=SLA * 60)

ROOT = Path("output/integrated")
ROOT.mkdir(parents=True, exist_ok=True)
LOAD_LIMIT = int(os.getenv("LOAD_LIMIT_SECONDS", "6"))
if LOAD_LIMIT <= 0:
    raise ValueError("LOAD_LIMIT_SECONDS must be positive")
VALUE_RULES = json.loads(Path("monitoring/value_rules.json").read_text(encoding="utf-8-sig"))
PARTITIONS = tuple(json.loads(Path("data_platform/datasets/cities.json").read_text()))
marker = ROOT / "volume-start"
if not marker.exists():
    marker.touch()
VOLUME_START = datetime.fromtimestamp(marker.stat().st_mtime, timezone.utc)
WEB = Path(__file__).parent
state = {"lab_cases":json.loads((WEB/"lab_cases.json").read_text()), "runs": [], "reports": [], "errors": ["Starting monitor"], "checked": None}
history = History(ROOT)
writer = AlertWriter(ROOT/"alerts", ROOT/"ledger.sqlite3")


def snapshot(source):
    with connect(source) as db:
        runs = rows(db, """SELECT DISTINCT ON (recent.run_id) recent.run_id,partition_key,started_at,
           finished_at,status,task,http_status,duration_ms,deployed_sha,
           m.scheduled_at,m.accepted_rows,w.received_at,w.response->'current' AS reading,w.response->'current'->>'time' AS observed_at
           FROM (SELECT * FROM observability.run_evidence WHERE dataset_id='weather'
           ORDER BY started_at DESC LIMIT 180) recent
           LEFT JOIN observability.weather_evidence w USING(request_id,run_id)
           LEFT JOIN LATERAL (
             SELECT scheduled_at,accepted_rows FROM observability.metrics
             WHERE run_id=recent.run_id AND stage='process' ORDER BY task_id DESC LIMIT 1
           ) m ON true
           ORDER BY recent.run_id,attempt DESC""")
        failed = {r["run_id"]:r for r in runs if r["status"] == "failed"}
        if failed:
            if source == "lab":
                for e in rows(db, """SELECT run_id,sqlstate,schema_version,md5(message) AS sql_digest
                        FROM observability.lab_events WHERE run_id=ANY(%s)""", list(failed)):
                    failed[e["run_id"]].update(e)
            for q in rows(db, """SELECT run_id,errors FROM observability.quality_evidence
                    WHERE run_id=ANY(%s) AND outcome='rejected'""", list(failed)):
                errors = q.get("errors") or []
                if errors and all(e.get("field") and e.get("rule") for e in errors):
                    failed[q["run_id"]]["quality_signature"] = sorted((e["field"],e["rule"]) for e in errors)
        for row in runs:
            assess(row, CONFIG.source_stale_seconds)
        if source == "lab":
            lab_batches(runs, ROOT/"volume-batches", PARTITIONS)
        else:
            scheduled_batches(runs, PARTITIONS, datetime.now(timezone.utc), VOLUME_START)
        assess_values(runs, VALUE_RULES)
        for row in runs:
            summarize(row, LOAD_LIMIT)
        return runs


async def investigate(source, row, candidate):
    rid = row["run_id"]
    report = ROOT / (rid+"_approval_package.json")
    if report.exists():
        return
    alert = writer.emit(candidate, timestamp=row["finished_at"])
    if not alert:
        alert = next((a for f in (ROOT/"alerts").glob("*/alert.json")
                      if (a := json.loads(f.read_text()))["run_id"] == rid), None)
    if not alert:
        raise RuntimeError("Missing alert file")
    trace = ROOT/(rid+"_trace.jsonl")
    if trace.exists():
        trace.replace(trace.with_suffix(".previous"))
    if row.get("stale"):
        alert = dict(alert, freshness_lag_minutes=row["source_age_seconds"]/60)
    if row.get("volume_alert"):
        alert = dict(alert, metadata={"volume": row["volume"]})
    if row.get("value_alerts"):
        alert = dict(alert, metadata={**alert.get("metadata", {}), "value_alerts":row["value_alerts"]})
    if row.get("issues"):
        alert = dict(alert, metadata={**alert.get("metadata", {}), "issues":row["issues"]})
    cfg = AgentConfig(freshness_sla_minutes=SLA, save_report_json=False, memory_db_path=ROOT/"memory.sqlite3",
                      checkpoint_db_path=ROOT/"checkpoints.sqlite3")
    result = await run_incident_agent(dict(alert,incident_id=rid),trace,config=cfg,
                                      evidence_client=PlatformClient(source,row))
    package = compatible(result)
    package["environment"] = source
    write_html_report(report, package)
    temp = report.with_suffix(".tmp")
    temp.write_text(json.dumps(package,indent=2),encoding="utf8")
    temp.replace(report)
    check = load_incident_bundle(report)
    if not check.is_valid:
        report.unlink()
        raise ValueError(check.schema_errors)
    print("Report ready",rid,package["status"],package["root_cause"])


async def poll():
    retry = {}
    jobs = {}
    failures = {}
    async def review(args):
        rid = args[1]["run_id"]
        try:
            await investigate(*args)
            Handler.reviews.submit(rid, state.get("groups", {}).get(rid))
            failures.pop(rid, None)
        except Exception as exc:
            retry[rid] = time.monotonic()+90
            reason = str(exc) if str(exc).startswith("Model HTTP ") else type(exc).__name__
            failures[rid] = f"{rid[:8]}: {reason}. Retrying in 90s"
            logging.warning("Investigation failed: %s", failures[rid])
        finally:
            jobs.pop(rid, None)

    while True:
        errors, runs, pending, groups = [], [], [], {}
        existing = {f.name.split("_")[0] for f in ROOT.glob("*_approval_package.json")}
        try:
            async with httpx.AsyncClient(timeout=4) as client:
                resp = await client.post(os.environ["PREFECT_API_URL"]+"/flow_runs/filter",
                      json={"limit":100,"sort":"START_TIME_DESC","flow_runs":{"state":{"type":{"any_":["FAILED","CRASHED","COMPLETED","RUNNING"]}}}})
                resp.raise_for_status()
                prefect = {r["id"]:r["state_type"] for r in resp.json()}
        except Exception:
            errors.append("Prefect unavailable")
            prefect = {}
        for source in ("live","lab"):
            try:
                batch = snapshot(source)
                for row in batch:
                    row["environment"] = source
                groups.update(correlate(batch, ROOT/(source+"-groups.sqlite3"), existing, GROUP_SECONDS))
                for row in batch:
                    rid = row["run_id"]
                    row.update(environment=source,prefect=prefect.get(rid))
                    runs.append(row)
                    if row.get("review_id", rid) != rid:
                        for candidate in detect([], [row], [], config=CONFIG):
                            if candidate.signal == (row.get("review_signal") or "task_failure"):
                                writer.emit(candidate, timestamp=row["finished_at"])
                        continue
                    if time.monotonic()>=retry.get(rid,0) and (row["status"]=="failed" or row.get("review_signal")) and row["finished_at"] and not (ROOT/(rid+"_approval_package.json")).exists():
                        for candidate in detect([], [row], [], config=CONFIG):
                            if row["status"] == "failed" or candidate.signal == row.get("review_signal"):
                                pending.append((source,row,candidate))
            except Exception:
                logging.exception("Snapshot failed")
                errors.append(source+" database unavailable")
        runs.sort(key=lambda r:r["started_at"],reverse=True)
        reports = sorted(ROOT.glob("*_approval_package.json"),key=lambda f:f.stat().st_mtime,reverse=True)
        errors.extend(warnings_for_schedule(runs))
        errors.extend(list(failures.values())[-3:])
        visible = {r["run_id"] for r in runs} | set(groups)
        try:
            incidents = history.sync(runs, existing)
        except Exception:
            logging.exception("Incident history unavailable")
            errors.append("Incident history unavailable")
            incidents = history.items
        state.update(incidents=incidents,provider=ModelConfig().provider, model=ModelConfig().model_name, runs=runs,groups=groups,reports=[p.name.split("_")[0] for p in reports if p.name.split("_")[0] in visible],
                     errors=errors,checked=datetime.now(timezone.utc))
        # Share the Groq budget with the separate Level 2 worker.
        if pending and not jobs and not Handler.reviews.busy():
            args = max(pending, key=lambda a:a[1]["started_at"])
            jobs[args[1]["run_id"]] = asyncio.create_task(review(args))
        await asyncio.sleep(3)


class Handler(ReviewRoutes, BaseHTTPRequestHandler):
    def groups(self):
        return state.get("groups", {})

    def log_message(self,*args):
        pass

    def do_GET(self):
        path=urlsplit(self.path).path
        if match := ROUTE.fullmatch(path):
            return self.review_get(match)
        if path == "/api/coverage":
            from level2.coverage import coverage, CLASSES
            results, _ = coverage(ROOT)
            return self.reply(json.dumps(dict(checked=len(results.keys() & CLASSES.keys()),
                                              total=len(CLASSES))), mime="application/json")
        if path == "/coverage":
            from level2.coverage import render
            return self.reply(render(ROOT))
        if path=="/api/status":
            data=json.dumps(state,default=str).encode()
            mime="application/json"
        elif path in ("/","/app.js","/graph.js","/explanations.js","/style.css"):
            file=WEB/("index.html" if path=="/" else path[1:])
            data=file.read_bytes()
            mime=mimetypes.guess_type(file)[0]
        elif path.startswith(("/api/run/","/api/context/")) and path.split("/")[-1] in state["reports"]:
            rid=path.split("/")[-1]
            report=json.loads((ROOT/(rid+"_approval_package.json")).read_text())
            if rid in state.get("groups", {}):
                report["incident_group"] = state["groups"][rid]
            if path.startswith("/api/context/"):
                try:
                    data=json.dumps(context(report),indent=2).encode()
                except (TypeError, ValueError):
                    return self.send_error(422,"Report failed the team contract checks")
            else:
                trace=[json.loads(l) for l in (ROOT/(rid+"_trace.jsonl")).read_text().splitlines() if l.strip()]
                data=json.dumps(dict(report=report,trace=trace)).encode()
            mime="application/json"
        else:
            return self.send_error(404)
        self.send_response(200)
        if path.startswith("/api/context/"):
            self.send_header("Content-Disposition", 'attachment; filename="incident-context.json"')
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)


if __name__=="__main__":
    from agent.llm import build_model_provider
    if ModelConfig().provider != "groq":
        raise RuntimeError("Live reviewer requires Groq")
    build_model_provider(ModelConfig())
    Handler.reviews = Reviews(ROOT)
    threading.Thread(target=lambda:asyncio.run(poll()),daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0",8501),Handler).serve_forever()
