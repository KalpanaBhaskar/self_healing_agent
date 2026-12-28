"""Exercise the deployed Groq reviewer with isolated evidence. No production DB access."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path("output/integrated")
BASE = "http://127.0.0.1:8501"
# Expected classes are used only after classification, never passed to the model.
CASES = {
    "query": "sql_transformation_error",
    "permissions": "auth_permissions_connectivity",
    "settings": "infra_config_change",
    "cloud-replay": "gcp_service_degradation",
}


def capture(case):
    if case == "cloud-replay":
        return "load", "BigQuery API quota exceeded on project analytics-prod", "fixture replay"
    # Same server version as the lab. No network, published ports or persistent volume.
    name = "drill-" + uuid4().hex
    subprocess.run(["docker","run","--rm","-d","--network","none","--name",name,
                    "--tmpfs","/var/lib/postgresql/data","-e","POSTGRES_PASSWORD="+uuid4().hex,
                    "postgres:16-alpine"],check=True,stdout=subprocess.DEVNULL)
    try:
        cmd = ["docker","exec",name]
        for _ in range(40):
            if not subprocess.run(cmd+["pg_isready","-q","-h","127.0.0.1","-U","postgres"]).returncode:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Disposable database not ready")
        def sql(query):
            return subprocess.run(cmd+["psql","-X","-U","postgres","-v","ON_ERROR_STOP=1","-c",query],
                                  text=True,capture_output=True)
        if case == "settings":
            # Exercise startup configuration before any SQL can run.
            def connect(value):
                return subprocess.run(["docker","exec","-e",f"PGOPTIONS=-c work_mem={value}",name,
                                       "psql","-X","-U","postgres","-c","SHOW work_mem"],
                                      text=True,capture_output=True)
            control = connect("4MB")
            control.check_returncode()
            failed = connect("4kB")
            if not failed.returncode or "outside the valid range" not in failed.stderr:
                raise RuntimeError("Expected startup failure was not observed")
            return "connect", ("Database client configuration check. Environment variable "
                "PGOPTIONS=-c work_mem=4MB connected successfully. With PGOPTIONS=-c work_mem=4kB "
                "the server rejected the connection at startup. " + failed.stderr.strip()), "disposable PostgreSQL"
        if case == "permissions":
            sql("CREATE ROLE loader; CREATE TABLE readings(value int); "
                "GRANT INSERT ON readings TO loader").check_returncode()
            statement = "SET ROLE loader; INSERT INTO readings VALUES (1)"
            sql(statement).check_returncode()
            change = "REVOKE INSERT ON readings FROM loader"
            sql(change).check_returncode()
            failure = sql(statement)
            if not failure.returncode or "permission denied for table" not in failure.stderr:
                raise RuntimeError("Expected permission failure was not observed")
            return "load", (f"PostgreSQL control succeeded: {statement}\n"
                            f"Executed access change: {change}\n"
                            f"Failed statement: {statement}\n{failure.stderr.strip()}"), "disposable PostgreSQL"
        if case != "query":
            raise ValueError("Unknown drill")
        task, signature = "transform", "division by zero"
        failing = "SELECT SUM(amount) / SUM(units) FROM (VALUES (10,0)) AS orders(amount,units)"
        control = failing.replace("(10,0)", "(10,2)")
        sql(control).check_returncode()
        failure = sql(failing)
        if not failure.returncode or signature not in failure.stderr:
            raise RuntimeError("Expected database failure was not observed")
        return task, f"PostgreSQL control succeeded: {control}\nFailed statement: {failing}\n{failure.stderr.strip()}", "disposable PostgreSQL"
    finally:
        subprocess.run(["docker","stop","-t","2",name],check=True,stdout=subprocess.DEVNULL)


async def investigate(data):
    from agent.config import AgentConfig, ModelConfig
    from agent.evidence_client import LocalEvidenceClient
    from agent.orchestrator import run_incident_agent
    from dashboard.compat import compatible
    from uuid import UUID
    from tempfile import TemporaryDirectory

    rid = str(UUID(data["run_id"]))
    if ModelConfig().provider != "groq":
        raise RuntimeError("Groq required")
    report = ROOT / (rid+"_approval_package.json")
    trace = ROOT / (rid+"_trace.jsonl")
    if report.exists() or trace.exists():
        raise ValueError("Use a new run ID")
    meta = dict(run_id=rid,task=data["task"],timestamp=data["timestamp"],status="failed")
    client = LocalEvidenceClient(store={"runs":{rid:{"run_meta":meta,
        "task_logs":{"status":"failed","log_text":data["log"],"origin":data["origin"]}}}})
    signal = dict(alert_id=rid,incident_id=rid,run_id=rid,signal="task_failure",
                  task=data["task"],timestamp=data["timestamp"])
    with TemporaryDirectory() as tmp:
        cfg = AgentConfig(save_report_json=False, reports_dir=Path(tmp),
            memory_db_path=Path(tmp)/"memory.db",checkpoint_db_path=Path(tmp)/"checkpoints.db")
        result = await run_incident_agent(signal, trace, evidence_client=client,config=cfg)
    p = compatible(result)
    p["environment"] = "replay" if data["origin"] == "fixture replay" else "postgres-lab"
    p["drill_source"] = data["origin"]
    temp = report.with_suffix(".tmp")
    temp.write_text(json.dumps(p,allow_nan=False),encoding="utf8")
    temp.replace(report)


def run(case, model):
    with urlopen(BASE+"/api/status",timeout=8) as response:
        if json.load(response)["provider"] != "groq":
            raise RuntimeError("Start the Groq reviewer first")
    task, log, origin = capture(case)
    rid = str(uuid4())
    print(case, origin, rid, log, sep="\n", flush=True)
    data = dict(run_id=rid,task=task,log=log,origin=origin,timestamp=datetime.now(timezone.utc).isoformat())
    folder = ROOT/"drills"
    folder.mkdir(exist_ok=True)
    (folder/(rid+".json")).write_text(json.dumps(dict(data,case=case)),encoding="utf8")
    worker = subprocess.run(["docker","exec","-i","-e","RCA_MODEL_NAME="+model,
                             "self_healing_agent-review-1","python","-m","level2.drills","--worker"],
                            input=json.dumps(data),text=True)
    if worker.returncode:
        raise SystemExit("Diagnosis incomplete. Check the Groq error above before repeating the drill.")
    print(BASE+"/review/"+rid,flush=True)
    with urlopen(Request(BASE+"/review/generate",data=("run_id="+rid).encode(),
                         headers={"Origin":BASE}),timeout=15) as response:
        response.read()
    path = ROOT/"level2"/(rid+"_level2_v1_approval_package.json")
    for _ in range(150):
        if path.exists():
            break
        if not (ROOT/"level2"/(rid+".pending")).exists():
            break
        time.sleep(2)
    if not path.exists():
        raise SystemExit("Check the review link for status or retry. No completed review counted.")
    p = json.loads(path.read_text(encoding="utf8"))
    r = p["ctx"]["report"]
    print("Observed",r["failure_class"],r["status"],p["advice"]["action"])
    if r["failure_class"] != CASES[case] or not p["advice"]["metadata"]["verification_passed"]:
        raise SystemExit("Inspect the classification and evidence before demonstrating this case.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        asyncio.run(investigate(json.load(sys.stdin)))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("case",choices=CASES)
        parser.add_argument("--model", choices=("openai/gpt-oss-120b", "openai/gpt-oss-20b"),
                            default="openai/gpt-oss-120b")
        args = parser.parse_args()
        run(args.case, args.model)
