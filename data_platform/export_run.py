"""Operator-only bundle export. Never give the agent access to Docker."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import requests

ROOT = Path(__file__).resolve().parents[1]


def select_run(source, run_id):
    # The only variable SQL value is a parsed UUID. The service and queries are fixed.
    service = {"lab": "labdb", "live": "postgres"}[source]
    if run_id:
        where = f"run_id='{UUID(str(run_id))}'"
    else:
        where = "status='failed'" if source == "lab" else "status='success'"
    lab = ("(SELECT to_jsonb(l) FROM observability.lab_results l WHERE l.run_id=r.run_id)"
           if source == "lab" else "NULL")
    query = f"""
        WITH r AS (
          SELECT * FROM observability.run_evidence WHERE {where} AND dataset_id='weather'
            AND status IN ('failed','success') ORDER BY started_at DESC,attempt DESC LIMIT 1
        )
        SELECT jsonb_build_object(
          'run',to_jsonb(r),
          'payload',(SELECT to_jsonb(p) FROM observability.weather_evidence p
                     WHERE p.request_id=r.request_id),
          'metrics',(SELECT jsonb_agg(m ORDER BY stage) FROM observability.metrics m
                     WHERE m.run_id=r.run_id),
          'attempts',(SELECT jsonb_agg(a ORDER BY attempt) FROM observability.run_evidence a
                      WHERE a.run_id=r.run_id),
          'quality',(SELECT jsonb_agg(q) FROM observability.quality_evidence q
                     WHERE q.run_id=r.run_id AND (NOT q.test_copy OR r.task='validate')),
          'lab_event',{lab},
          'schemas',(SELECT jsonb_agg(s ORDER BY version_id) FROM
            (SELECT * FROM observability.schema_history WHERE recorded_at<=r.finished_at
             ORDER BY version_id DESC LIMIT 2) s)
        ) FROM r"""
    command = ["docker", "compose", "exec", "-T", service, "sh", "-ec",
               'PGPASSWORD="$READER_PASSWORD" exec psql -X -h 127.0.0.1 -U evidence_reader '
               '-d platform -v ON_ERROR_STOP=1 -Atq']
    result = subprocess.run(command, input=query.encode(), cwd=ROOT / "data_platform",
                            stdout=subprocess.PIPE, check=True, timeout=25)
    if not result.stdout.strip():
        raise SystemExit("No matching finished weather run. Specify a run UUID or run the lab first.")
    return json.loads(result.stdout)


def logs(run_id):
    # Restrict export to structured pipeline messages, never arbitrary tracebacks.
    response = requests.post("http://127.0.0.1:4200/api/logs/filter", timeout=5,
                             json={"logs": {"flow_run_id": {"any_": [run_id]}},
                                   "limit": 100, "sort": "TIMESTAMP_ASC"})
    response.raise_for_status()
    allowed = re.compile(r"Attempt \d+: HTTP (?:\d+|None), \d+ ms, \w+|"
                         r"Table schema version \d+|"
                         r"(?:fetch|process) \| \w+ \| duration_ms=\d+ \| task_id=[a-f0-9-]+")
    return [f"{row['timestamp']} {row['id']} {row['message'].strip()}"
            for row in response.json() if row["flow_run_id"] == run_id
            and allowed.fullmatch(row["message"].strip())]


def export(source, data):
    run = data.pop("run")
    rid = str(UUID(run["run_id"]))
    payload = data.pop("payload", None) or {}
    missing = [key for key in ("deployed_sha", "base_sha") if not run.get(key)]
    missing.extend(key for key in ("metrics", "schemas", "quality") if not data.get(key))
    try:
        messages = logs(rid)
    except requests.RequestException:
        messages = []
    files = {}
    if messages:
        files["task.log"] = "\n".join(messages) + "\n"
    else:
        missing.append("filtered Prefect logs")
    if payload.get("response") is not None:
        files["raw.json"] = payload["response"]
    else:
        missing.append("public weather fields")
    if payload.get("validation_copy") is not None:
        files["validation_input.json"] = payload["validation_copy"]
    stamp = run["finished_at"]
    run.update(city=run["partition_key"], timestamp=stamp, source=source,
               payload_path="raw.json" if "raw.json" in files else None)
    files["run.json"] = run
    files["evidence.json"] = data
    files["signal.json"] = dict(incident_id=rid, run_id=rid, city=run["city"],
                                timestamp=stamp, task=run["task"],
                                signal="task_failure" if run["status"] == "failed" else "completed_run")
    parent = ROOT / "output" / "runs"
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / rid
    if target.exists():
        raise SystemExit(f"Already exported. Existing bundle preserved at {target.relative_to(ROOT)}")
    with TemporaryDirectory(dir=parent) as tmp:
        stage = Path(tmp) / rid
        stage.mkdir()
        hashes = {}
        for name, value in files.items():
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
            content = text.encode()
            hashes[name] = hashlib.sha256(content).hexdigest()
            (stage / name).write_bytes(content)
        manifest = dict(run_id=rid, source=source, missing=missing, sha256=hashes,
                        payload_policy="Weather field projection. Original checksum is in run.json.")
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
        stage.rename(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["live", "lab"], required=True)
    parser.add_argument("--run-id", type=UUID)
    args = parser.parse_args()
    print(export(args.source, select_run(args.source, args.run_id)).relative_to(ROOT))
