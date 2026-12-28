"""Show only recorded, validated Groq reviews. Drill expectations are never agent inputs."""
from html import escape
import json
import re
from level2.drills import CASES
from level2.platform import validate

CLASSES = {
    "data_pipeline_failure": ("Pipeline failure", "slow"),
    "schema_contract_change": ("Schema or contract", "schema"),
    "sql_transformation_error": ("SQL or transformation", "query"),
    "gcp_service_degradation": ("GCP service", "cloud-replay"),
    "auth_permissions_connectivity": ("Access and permissions", "permissions"),
    "infra_config_change": ("Infrastructure or configuration", "settings"),
    "api_rate_limit_dependency": ("API or dependency", "upstream"),
    "data_quality_source_anomaly": ("Data quality", "value"),
    "framework_app_code_defect": ("Application code", "lookup"),
}


def inspect_package(root, path):
    p = json.loads(path.read_text(encoding="utf8"))
    ctx, advice = p["ctx"], p["advice"]
    validate(ctx,p["impact"],advice,p)
    r = ctx["report"]
    rid = r["run_id"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", rid) or path.name != f"{rid}_level2_v1_approval_package.json":
        raise ValueError("Run ID mismatch")
    usage, meta = r["usage"], advice["metadata"]
    if (usage["model_provider"] != "groq" or not usage["llm_calls"] or not usage["total_tokens"]
            or "groq_chat_completions" not in meta["tools_used"] or meta["error"]
            or not meta["token_usage"]["total_tokens"] or not meta["verification_passed"]
            or r["status"] == "false_alarm" or not r["evidence"] or not r["evidence_ids"]
            or not (root/(rid+"_trace.jsonl")).stat().st_size or not path.with_suffix(".html").stat().st_size):
        raise ValueError("Incomplete review")
    source = {"lab":"Weather Lab", "live":"Scheduled", "postgres-lab":"PostgreSQL drill",
              "replay":"Fixture replay"}[r["environment"]]
    if r["environment"] in ("postgres-lab", "replay"):
        record = json.loads((root/"drills"/(rid+".json")).read_text(encoding="utf8"))
        if CASES[record["case"]] != r["failure_class"] or record["run_id"] != rid:
            raise ValueError("Classification mismatch")
    return dict(run_id=rid, category=r["failure_class"],source=source,status=r["status"],
                action=advice["action"],tokens=usage["total_tokens"]+meta["token_usage"]["total_tokens"])


def coverage(root):
    results, attempts = {}, []
    paths = sorted((root/"level2").glob("*_level2_v1_approval_package.json"),
                   key=lambda f:f.stat().st_mtime, reverse=True)
    for path in paths:
        try:
            record = inspect_package(root, path)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        results.setdefault(record["category"],record)
    for path in sorted((root/"drills").glob("*.json"),key=lambda f:f.stat().st_mtime,reverse=True):
        rid = path.stem
        if not re.fullmatch(r"[a-f0-9-]{36}", rid):
            continue
        try:
            case = json.loads(path.read_text(encoding="utf8"))["case"]
            source = root/(rid+"_approval_package.json")
            actual = json.loads(source.read_text(encoding="utf8"))["failure_class"] if source.exists() else None
            done = root/"level2"/(rid+"_level2_v1_approval_package.json")
            status = "Diagnosis incomplete"
            if actual:
                status = "Review incomplete"
            if done.exists():
                try:
                    inspect_package(root, done)
                    status = "Checked"
                except (ValueError,KeyError,TypeError,OSError):
                    status = "Inspect review"
            if actual and actual != CASES[case]:
                status = "Class mismatch"
            attempts.append((case, rid, actual, status))
        except (OSError,ValueError,KeyError,TypeError):
            continue
    return results, attempts


def render(root):
    data, attempts = coverage(root)
    rows = []
    for category,(label,case) in CLASSES.items():
        command = "python -B -m level2.drills " + case if case in CASES else "./Run-FailureLab.ps1 -Case " + case
        r = data.get(category)
        detail = '<td colspan="3">No verified review yet</td>'
        if r:
            detail = f"""<td>{escape(r['source'])}</td><td>{escape(r['status'])}<br>{escape(r['action'])}</td>
            <td><a href="/review/{r['run_id']}/v/1">{r['run_id'][:8]} ↗</a><br>{r['tokens']:,} tokens</td>"""
        rows.append(f"<tr><td><b>{label}</b><br><code>{command}</code></td>{detail}</tr>")
    history = []
    for case,rid,actual,status in attempts[:20]:
        link = f'<a href="/review/{rid}">{rid[:8]} ↗</a>' if actual else rid[:8]
        history.append(f"<tr><td>{escape(case)}</td><td>{link}</td><td>{escape(str(actual or '—'))}</td><td>{status}</td></tr>")
    count = sum(k in data for k in CLASSES)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Groq coverage</title><style>body{{font:16px/1.5 system-ui;background:#f2f7f8;color:#112d3e;max-width:1100px;margin:3% auto;padding:16px}}
    table{{width:100%;border-collapse:collapse;background:white}}th,td{{text-align:left;padding:14px;border-bottom:1px solid #d8e4ea}}
    th{{color:white;background:#06484b}}a,b{{color:#00645d}}code{{font-size:13px}}section{{overflow:auto}}</style>
    <a href="/">← Incident review</a><h1>Groq reviews · {count} of 9 classes</h1>
    <p>Latest qualifying first review per class. A check means both model stages recorded usage and the recommendation passed verification.
    An uncertain diagnosis can still pass. A replay uses a saved example, not a live cloud outage.</p>
    <section><table><tr><th>Case and PowerShell command</th><th>Evidence source</th><th>Finding and action</th><th>Review</th></tr>
    {''.join(rows)}</table></section><h2>Recent extended drills</h2>
    <p>Refresh for progress. An incomplete diagnosis may still be running. Check the terminal before repeating a command.</p>
    <section><table><tr><th>Drill</th><th>Run</th><th>Observed class</th><th>Result</th></tr>{''.join(history)}</table></section></html>"""
