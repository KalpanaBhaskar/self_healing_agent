"""Read-only preflight for recorded reviews. Never submits decisions or calls a model."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from urllib.request import urlopen

from level2.platform import validate


def audit(root):
    usage = Counter()
    classes = Counter()
    paths = sorted((root / "level2").glob("*_approval_package.json"))
    if not paths:
        raise ValueError("No completed Level 2 reviews found")
    seen = set()
    models = set()
    for path in paths:
        p = json.loads(path.read_text(encoding="utf8"))
        ctx, advice = p["ctx"], p["advice"]
        validate(ctx, p["impact"], advice, p)
        rid, v = ctx["run_id"], ctx["version"]
        report, meta = ctx["report"], advice["metadata"]
        if path.name != f"{rid}_level2_v{v}_approval_package.json":
            raise ValueError(f"Wrong version or run in {path.name}")
        if not path.with_suffix(".html").stat().st_size:
            raise ValueError(f"Empty HTML export for {rid}")
        if meta["error"] or not meta["token_usage"]["total_tokens"]:
            raise ValueError(f"Missing advice usage for {rid}")
        if v > 1:
            parent = root / "level2" / f"{rid}_level2_v{v-1}_approval_package.json"
            if json.loads(parent.read_text(encoding="utf8"))["ctx"]["report"] != report:
                raise ValueError(f"Changed source report for {rid}")
            with closing(sqlite3.connect((root / "review.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)) as db:
                link = db.execute("""SELECT 1 FROM review_returns WHERE incident_id=? AND run_id=?
                    AND parent_version=? AND child_version=? AND review_question=? AND status='linked'""",
                    (ctx["incident_id"],rid,v-1,v,ctx["review_question"])).fetchone()
            if not link:
                raise ValueError(f"Missing return link for {rid} v{v}")
        initial = report["usage"]
        if rid not in seen:
            trace = root / (rid+"_trace.jsonl")
            events = [json.loads(line) for line in trace.read_text(encoding="utf8").splitlines() if line.strip()]
            if not events or not all(isinstance(event, dict) for event in events):
                raise ValueError(f"No trace for {rid}")
            seen.add(rid)
            classes[report["failure_class"]] += 1
            usage.update(rca_tokens=initial["total_tokens"], tool_calls=initial["tool_calls"])
        usage.update(advice_tokens=meta["token_usage"]["total_tokens"])
        models.add((initial["model_provider"], initial["model_name"], meta["model_name"], meta["prompt_version"]))
        flag = "checked" if meta["verification_passed"] else "inspect verification notes"
        print(f'{report["environment"]} {rid} v{v} | {report["failure_class"]} | {advice["action"]} | {flag}')
    print(f"{len(paths)} packages from {len(seen)} incidents, {len(classes)} distinct classes")
    print("Models (provider, RCA, advice, prompt)", sorted(models))
    print("Recorded usage, each investigation counted once", dict(usage))
    print("Total recorded tokens", usage["rca_tokens"] + usage["advice_tokens"])


def main():
    root = Path("output/integrated")
    audit(root)
    with urlopen("http://127.0.0.1:8501/api/status", timeout=8) as response:
        state = json.load(response)
    age = (datetime.now(timezone.utc)-datetime.fromisoformat(state["checked"])).total_seconds()
    print("Monitor", state["provider"], state["model"], "age", round(age), "seconds")
    print("Pending reviews", len(list((root / "level2").glob("*.pending"))))
    if state["errors"] or age > 45 or state["provider"] != "groq" or not state["runs"]:
        raise SystemExit(f'Monitor needs attention. {state["errors"]}')
    print("Dashboard is reporting fresh status.")


if __name__ == "__main__":
    main()
