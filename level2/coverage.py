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
        detail = '<span class="pending">No verified review yet</span>'
        if r:
            style = "good" if r["status"] == "confirmed" else "pending"
            source = "GCP replay" if r["source"] == "Fixture replay" else r["source"]
            detail = f"""<span class="source">{escape(source)}</span>
            <div><span class="{style}">{escape(r['status'].replace('_',' ').capitalize())}</span>
            <div class="action">{escape(r['action'].capitalize())}</div></div>
            <div><a class="open" href="/review/{r['run_id']}/v/1">Open review ↗</a>
            <small>{r['run_id'][:8]} · {r['tokens']:,} tokens</small></div>"""
        rows.append(f"""<div class="case"><div><b>{label}</b>
        <details><summary>Run in PowerShell</summary><code>{command}</code></details></div>{detail}</div>""")
    history = []
    for case,rid,actual,status in attempts[:20]:
        link = f'<a href="/review/{rid}">{rid[:8]} ↗</a>' if actual else rid[:8]
        observed = CLASSES.get(actual, (actual or "—",))[0]
        history.append(f"<tr><td>{escape(case)}</td><td>{link}</td><td>{escape(observed)}</td><td>{status}</td></tr>")
    count = sum(k in data for k in CLASSES)
    replays = sum(data[k]["source"] == "Fixture replay" for k in CLASSES if k in data)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Groq coverage · Current</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#f3f6f8;color:#142e3f;font:15px/1.5 "Segoe UI",system-ui,sans-serif}}
    main,header div{{max-width:1140px;width:94%;margin:auto}}header{{background:#0f2938;color:white}}
    header div{{display:flex;align-items:center;gap:22px;min-height:68px}}header b{{font-size:22px}}
    header a{{color:#def4f0}}header span{{color:#80efd2;font-weight:700}}a{{color:#006458;font-weight:600;text-decoration:none}}a:hover{{text-decoration:underline}}
    .intro{{display:flex;justify-content:space-between;gap:18px;align-items:center;margin:26px 0 20px}}
    h1,p{{margin:0}}h1{{letter-spacing:-1px;font-size:30px}}p,small,summary{{color:#536879}}p{{max-width:650px}}
    .score{{border-radius:14px;background:#0a4947;padding:16px 24px;color:#cff6ef;min-width:235px}}
    .score b{{font-size:23px;color:white;display:block}}.card{{background:white;border:1px solid #dce5eb;border-radius:14px;overflow:hidden}}
    .case{{display:grid;grid-template-columns:1.55fr 1fr 1fr 1fr;align-items:center;gap:14px;padding:15px 22px;border-bottom:1px solid #e4ecf0}}
    .case:last-child{{border:0}}.head{{background:#e7eff2;color:#41586a;font-size:12px;letter-spacing:1px;text-transform:uppercase;font-weight:700;padding-block:10px}}
    summary{{cursor:pointer;font-weight:600;font-size:13px}}.case summary{{margin-top:4px;color:#006458}}
    code{{display:block;overflow-wrap:anywhere;user-select:all;background:#eff5f6;padding:8px;margin-top:6px;border-radius:6px}}
    .pending,.good{{background:#fff2d7;color:#834907;padding:4px 9px;border-radius:7px;font-weight:650;font-size:13px}}
    .good{{background:#dcf6ec;color:#00614c}}.action,small{{display:block;margin-top:5px;font-size:13px}}
    .open{{display:inline-block;color:#005a50;background:#e1f6f0;padding:6px 12px;border:1px solid #badecf;border-radius:7px}}
    .history{{margin:18px 0 40px;padding:18px;overflow:auto}}.history summary{{font-size:16px;color:#006458}}
    table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:12px;border-bottom:1px solid #e5ecf1}}
    @media(max-width:740px){{.intro{{display:block}}.score{{margin-top:12px}}.case{{grid-template-columns:1fr 1fr;padding:15px;gap:14px 8px}}
    .head,header b{{display:none}}.source{{font-size:13px}}.open{{padding:6px 8px}}header div{{justify-content:space-between}}}}
    </style></head><body><header><div><b>Current</b><a href="/">← Incident review</a><span>Groq coverage</span></div></header>
    <main><div class="intro"><div><h1>Groq coverage</h1>
    <p>Each row shows the latest verified v1 report. An uncertain finding means the cause still needs evidence. GCP uses a replayed log.</p></div>
    <div class="score"><b>{count} of {len(CLASSES)} classes</b>{count-replays} scheduled or lab · {replays} replay</div></div>
    <section class="card"><div class="case head"><span>Failure class</span><span>Evidence source</span><span>Finding &amp; action</span><span>Saved report</span></div>
    {''.join(rows)}</section>
    <details class="card history"><summary>Recent extended drills · {len(history)} attempts</summary>
    <p>Refresh to see progress. A failed attempt stays here even if an earlier review passed. GCP replay uses an example log. It does not indicate a live cloud outage.</p>
    <table><tr><th>Drill</th><th>Run</th><th>Observed class</th><th>Result</th></tr>{''.join(history)}</table></details></main></body></html>"""
