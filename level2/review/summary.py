"""Person 04 Level 2 read-only review summary UI.

Builds a structured summary view model and standalone escaped HTML screen from
the exact six-key approval package produced by level2.review.package().
Reuses the existing dashboard/graph.js evidence-node structure and visual
tokens without modifying dashboard/live.py or any other teammate's module.
"""

from __future__ import annotations

import html
import json
from typing import Any


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _first_present(sources: list[tuple[dict[str, Any], str]]) -> Any:
    for mapping, key in sources:
        if key in mapping and mapping[key] is not None:
            val = mapping[key]
            if isinstance(val, str) and not val.strip():
                continue
            return val
    return None


def _text(value: Any, fallback: str = "Not provided") -> str:
    if value is None:
        return fallback
    if isinstance(value, bool):
        return "Yes" if value else "No"
    text = str(value).strip()
    return text if text else fallback


def _format_confidence_display(confidence: Any) -> str:
    if confidence is None or isinstance(confidence, bool):
        return "Unavailable"
    if isinstance(confidence, (int, float)):
        return f"{confidence} ({round(confidence * 100)}%)"
    return str(confidence)


def _graph_node_id(evidence_id: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in evidence_id)
    return f"evidence-node-{safe}"


def _build_evidence_index(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for item in _as_list(report.get("evidence")):
        if isinstance(item, dict) and isinstance(item.get("evidence_id"), str):
            ev_id = item["evidence_id"].strip()
            if ev_id:
                index[ev_id] = item
    return index


def _collect_uncertainties(report: dict[str, Any], rca: dict[str, Any], impact: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    sources: list[tuple[str, Any]] = [
        ("Missing evidence (impact)", impact.get("missing")),
        ("Missing evidence (report)", report.get("missing_evidence")),
        ("Missing evidence (RCA)", rca.get("missing_evidence")),
        ("Uncertainties", report.get("uncertainties")),
        ("Assumptions", report.get("assumptions")),
        ("Contradictions (report)", report.get("contradictions")),
        ("Contradictions (RCA)", rca.get("contradictions")),
        ("Limitations", report.get("limitations")),
    ]
    verification = _as_dict(rca.get("verification"))
    if verification:
        sources.append(("Missing evidence (verification)", verification.get("missing_evidence")))
        sources.append(("Contradictions (verification)", verification.get("contradictions")))
        sources.append(("Verification notes", verification.get("notes")))

    for label, raw in sources:
        if isinstance(raw, list) and raw:
            items.append({"category": label, "items": list(raw)})
        elif isinstance(raw, str) and raw.strip():
            items.append({"category": label, "items": [raw.strip()]})
    return items


def _collect_citations(
    report: dict[str, Any],
    rca: dict[str, Any],
    impact: dict[str, Any],
    advice: dict[str, Any],
) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()

    def _add_all(raw: Any) -> None:
        for entry in _as_list(raw):
            if isinstance(entry, str) and entry.strip() and entry not in seen:
                seen.add(entry)
                ordered.append(entry)

    for step in _as_list(rca.get("causal_chain")):
        if isinstance(step, dict):
            _add_all(step.get("evidence_ids"))
    _add_all(impact.get("evidence_ids"))
    for aff in _as_list(impact.get("affected")):
        if isinstance(aff, dict):
            _add_all(aff.get("evidence_ids"))
    _add_all(advice.get("evidence_ids"))
    _add_all(report.get("evidence_ids"))
    return ordered


def build_summary_view(package: dict[str, Any]) -> dict[str, Any]:
    """Derive a read-only summary view model directly from a Level 2 approval package.

    Never mutates the input package and never invents or recomputes confidence.
    """
    if not isinstance(package, dict):
        raise ValueError("Package must be a JSON object.")

    ctx = _as_dict(package.get("ctx"))
    report = _as_dict(ctx.get("report"))
    signal = _as_dict(ctx.get("signal"))
    rca = _as_dict(report.get("rca"))
    summary = _as_dict(report.get("summary"))
    impact = _as_dict(package.get("impact"))
    advice = _as_dict(package.get("advice"))

    evidence_index = _build_evidence_index(report)
    cited_ids = _collect_citations(report, rca, impact, advice)
    citations = [
        {
            "evidence_id": ev_id,
            "resolved": ev_id in evidence_index,
            "source": evidence_index[ev_id].get("source") if ev_id in evidence_index else None,
            "anchor": _graph_node_id(ev_id),
        }
        for ev_id in cited_ids
    ]

    applied = package.get("applied")
    what_broke = _first_present(
        [(report, "symptom"), (rca, "symptom"), (summary, "what"), (signal, "signal")]
    )
    root_cause = _first_present([(report, "root_cause"), (rca, "root_cause"), (summary, "why")])
    confidence = _first_present(
        [(report, "confidence"), (rca, "confidence"), (summary, "confidence")]
    )

    return {
        "overview": {
            "incident_id": _first_present([(ctx, "incident_id"), (report, "incident_id")]),
            "run_id": _first_present([(ctx, "run_id"), (report, "run_id")]),
            "version": package.get("version"),
            "incident_status": report.get("status"),
            "approval_status": package.get("approval_status"),
            "applied": applied,
            "applied_label": "NOT APPLIED" if applied is False else f"INVALID ({applied})",
            "review_question": ctx.get("review_question"),
        },
        "summary": {
            "what_broke": what_broke,
            "why": root_cause,
            "proposed_action": advice.get("action"),
            "rationale": advice.get("rationale"),
            "confidence": confidence,
            "confidence_display": _format_confidence_display(confidence),
        },
        "uncertainties": _collect_uncertainties(report, rca, impact),
        "details": {
            "target": advice.get("target"),
            "proposal": advice.get("proposal"),
            "risks": list(_as_list(advice.get("risks"))),
            "validation": list(_as_list(advice.get("validation"))),
            "rollback": advice.get("rollback"),
            "impact": {
                "timeline": list(_as_list(impact.get("timeline"))),
                "upstream": list(_as_list(impact.get("upstream"))),
                "downstream": list(_as_list(impact.get("downstream"))),
                "affected": list(_as_list(impact.get("affected"))),
                "missing": list(_as_list(impact.get("missing"))),
                "evidence_ids": list(_as_list(impact.get("evidence_ids"))),
            },
            "citations": citations,
            "missing_graph_references": [c["evidence_id"] for c in citations if not c["resolved"]],
        },
        "evidence_records": [
            {
                "evidence_id": ev_id,
                "anchor": _graph_node_id(ev_id),
                "source": rec.get("source"),
                "record": rec,
            }
            for ev_id, rec in evidence_index.items()
        ],
    }


def _render_evidence_links(ev_ids: list[Any], evidence_index: dict[str, dict[str, Any]]) -> str:
    if not ev_ids:
        return '<span class="muted">None cited</span>'
    parts = []
    for raw in ev_ids:
        ev_id = str(raw)
        if ev_id in evidence_index:
            anchor = _graph_node_id(ev_id)
            parts.append(
                f'<a class="ev-link" href="#{_esc(anchor)}" '
                f'data-evidence-id="{_esc(ev_id)}">{_esc(ev_id)}</a>'
            )
        else:
            parts.append(
                f'<span class="ev-missing" data-evidence-id="{_esc(ev_id)}" '
                f'title="Reference not found in report evidence">{_esc(ev_id)} (unresolved)</span>'
            )
    return " ".join(parts)


def _render_list(items: list[Any], empty_text: str = "None provided.") -> str:
    if not items:
        return f'<p class="muted">{_esc(empty_text)}</p>'
    lis = []
    for item in items:
        if isinstance(item, dict):
            lis.append(f"<li><pre>{_esc(json.dumps(item, indent=2, ensure_ascii=False))}</pre></li>")
        else:
            lis.append(f"<li>{_esc(item)}</li>")
    return "<ul>" + "".join(lis) + "</ul>"


def _render_graph_panel(
    view: dict[str, Any],
    report: dict[str, Any],
    evidence_index: dict[str, dict[str, Any]],
) -> str:
    """Render an evidence link graph compatible with dashboard/graph.js conventions.

    Uses only recorded evidence items and references; never invents nodes or edges.
    """
    overview = view["overview"]
    citations = view["details"]["citations"]
    signal_label = _text(view["summary"]["what_broke"], "Signal")
    status = _text(overview["incident_status"], "unknown")
    finding_class = "confirmed" if status == "confirmed" else "uncertain"
    finding_title = (
        "False alarm"
        if status == "false_alarm"
        else ("Root cause confirmed" if status == "confirmed" else "Assessment")
    )

    proof_nodes = []
    for cite in citations:
        ev_id = cite["evidence_id"]
        anchor = cite["anchor"]
        if cite["resolved"]:
            rec = evidence_index[ev_id]
            source = _text(rec.get("source"), "evidence")
            proof_nodes.append(
                f'<a class="gn proof" id="{_esc(anchor)}" href="#{_esc(anchor)}" '
                f'data-evidence-id="{_esc(ev_id)}" data-source="{_esc(source)}">'
                f"<b>{_esc(ev_id)} · {_esc(source)}</b>"
                f"<span>Click to inspect record</span>"
                f"</a>"
            )
        else:
            proof_nodes.append(
                f'<div class="gn uncertain" id="{_esc(anchor)}" data-evidence-id="{_esc(ev_id)}">'
                f"<b>{_esc(ev_id)} · Unresolved reference</b>"
                f"<span>Not found in report evidence</span>"
                f"</div>"
            )

    middle_html = "".join(proof_nodes) or '<p class="emptyGraph">No linked evidence available.</p>'
    return (
        '<div class="graph" data-graph-mode="recorded-only">'
        '<div class="map">'
        '<div class="lane"><strong>01 &nbsp; Signal</strong>'
        f'<div class="gn signal"><b>{_esc(signal_label)}</b>'
        f"<span>Run {_esc(_text(overview['run_id']))}</span></div></div>"
        f'<div class="lane"><strong>02 &nbsp; Cited evidence</strong>{middle_html}</div>'
        '<div class="lane"><strong>03 &nbsp; Finding</strong>'
        f'<div class="gn {finding_class}"><b>{_esc(finding_title)}</b>'
        f"<span>{_esc(_text(view['summary']['why']))}</span></div></div>"
        "</div>"
        "</div>"
    )


def render_summary_html(
    package: dict[str, Any],
    *,
    include_live_graph_script: bool = False,
) -> str:
    """Render a read-only Level 2 review summary HTML page from the final package.

    When include_live_graph_script=True (for mounting under dashboard/live.py),
    references /style.css and /graph.js. Default is fully self-contained HTML.
    """
    view = build_summary_view(package)
    overview = view["overview"]
    summary = view["summary"]
    details = view["details"]
    impact = details["impact"]

    ctx = _as_dict(package.get("ctx"))
    report = _as_dict(ctx.get("report"))
    evidence_index = _build_evidence_index(report)

    is_false_alarm = overview["incident_status"] == "false_alarm"
    status_tag_class = "" if overview["incident_status"] == "confirmed" else "gold"
    applied_badge = _esc(overview["applied_label"])

    uncertainties_html = (
        "".join(
            f"<h3>{_esc(group['category'])}</h3>{_render_list(group['items'])}"
            for group in view["uncertainties"]
        )
        if view["uncertainties"]
        else '<p class="muted">No uncertainties, missing evidence, or contradictions recorded.</p>'
    )

    affected_rows = []
    for item in impact["affected"]:
        if isinstance(item, dict):
            ev_html = _render_evidence_links(_as_list(item.get("evidence_ids")), evidence_index)
            affected_rows.append(
                "<tr>"
                f"<td>{_esc(_text(item.get('component')))}</td>"
                f"<td>{_esc(_text(item.get('status')))}</td>"
                f"<td>{ev_html}</td>"
                "</tr>"
            )
    affected_html = (
        "<table><thead><tr><th>Component</th><th>Status</th><th>Evidence</th></tr></thead>"
        f"<tbody>{''.join(affected_rows)}</tbody></table>"
        if affected_rows
        else '<p class="muted">No affected components recorded.</p>'
    )

    evidence_details_html = "".join(
        f'<details class="ev-detail" id="detail-{_esc(item["anchor"])}" '
        f'data-evidence-id="{_esc(item["evidence_id"])}">'
        f'<summary>{_esc(item["evidence_id"])} · {_esc(_text(item["source"], "unknown"))}</summary>'
        f'<pre>{_esc(json.dumps(item["record"], indent=2, ensure_ascii=False))}</pre>'
        "</details>"
        for item in view["evidence_records"]
    ) or '<p class="muted">No evidence records present in this package.</p>'

    missing_refs = details["missing_graph_references"]
    missing_refs_html = (
        f'<p class="warn">Unresolved graph evidence references: '
        f'{_esc(", ".join(missing_refs))}</p>'
        if missing_refs
        else ""
    )

    false_alarm_notice = (
        '<p class="note">This incident was classified as a <strong>false alarm</strong>. '
        "No remediation proposal is permitted or required.</p>"
        if is_false_alarm
        else ""
    )

    head_assets = (
        '<link rel="stylesheet" href="/style.css"><script defer src="/graph.js"></script>'
        if include_live_graph_script
        else ""
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Review Summary — {_esc(_text(overview["incident_id"]))}</title>
{head_assets}
<style>
  *{{box-sizing:border-box}}
  body{{margin:0;background:#f2f5f8;color:#172c3d;font:15px/1.5 "Segoe UI",system-ui,sans-serif;--muted:#536778;--rule:#dee6eb;--green:#006c5b}}
  .wrap{{width:min(1180px,94%);margin:1.5rem auto}}
  header{{background:#102b3b;color:white;padding:1rem 1.5rem}}
  header .wrap{{margin:0 auto;display:flex;align-items:center;gap:14px;flex-wrap:wrap}}
  header h1{{margin:0;font-size:1.25rem}}
  .grow{{flex:1}}
  .tag{{display:inline-flex;background:#e1f5ef;color:#046957;padding:4px 10px;font-size:12px;border-radius:6px;font-weight:700}}
  .tag.gold{{background:#fff3d6;color:#854d09}}
  .tag.not-applied{{background:#fef3c7;color:#92400e;border:1px solid #f59e0b}}
  article,.card{{background:white;border:1px solid var(--rule);border-radius:14px;padding:1.25rem 1.5rem;margin-bottom:1rem}}
  h2{{margin:0 0 0.75rem;font-size:1.1rem}}
  h3{{margin:0.85rem 0 0.35rem;font-size:0.96rem;color:#334155}}
  .stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:0.75rem;margin:0.75rem 0}}
  .stat{{border:1px solid var(--rule);border-radius:10px;padding:0.7rem 0.9rem;background:#f8fafc}}
  .stat small{{display:block;color:var(--muted);font-size:12px}}
  .stat b{{font-size:1rem;overflow-wrap:anywhere}}
  .finding{{background:#f0f7f7;border:1px solid #dbeceb;border-radius:10px;padding:1rem 1.2rem;margin:0.75rem 0}}
  .muted{{color:var(--muted)}}
  .note{{background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:0.65rem 0.9rem;color:#92400e}}
  .warn{{background:#ffebe5;border:1px solid #efbeac;border-radius:8px;padding:0.55rem 0.85rem;color:#a5331c}}
  details{{border-top:1px solid #e9eef1;padding:0.75rem 0}}
  details:first-of-type{{border-top:0}}
  summary{{cursor:pointer;font-weight:600}}
  table{{width:100%;border-collapse:collapse;margin:0.4rem 0}}
  th,td{{text-align:left;border:1px solid var(--rule);padding:0.45rem 0.65rem;font-size:0.92rem;vertical-align:top}}
  th{{background:#f1f5f9}}
  pre{{white-space:pre-wrap;word-break:break-word;padding:0.75rem;border-radius:8px;background:#102b3b;color:#d9f5ed;max-height:280px;overflow:auto;font:12.5px/1.5 Consolas,monospace}}
  .card{{overflow-wrap:anywhere;overflow-x:auto}}
  .reviewActions{{display:flex;align-items:center;gap:12px 18px;flex-wrap:wrap}}
  .reviewMenu a{{font-size:14px;color:#006457;font-weight:600;text-decoration:none}}
  .reviewMenu a:hover{{text-decoration:underline}}
  .reviewActions .coverageBack,.reviewActions .decide{{padding:8px 13px;border-radius:8px;background:#d9f7ec}}
  .reviewActions .decide{{margin-left:auto;background:#006759;color:white}}
  .reviewMenu p{{margin:12px 0}}
  .reviewMenu h2{{margin-top:16px}}
  #human-review-decisions button{{padding:10px 15px;cursor:pointer}}
  #human-review-decisions input,#human-review-decisions textarea{{font:inherit;border:1px solid #a2b7be;border-radius:7px}}
  @media(max-width:650px){{.reviewActions .decide{{width:100%;text-align:center}}.card{{padding:1rem}}}}
  .ev-link{{display:inline-block;background:#e1f5ef;color:#046957;padding:1px 7px;border-radius:5px;text-decoration:none;font-weight:600;font-size:0.86em}}
  .ev-missing{{display:inline-block;background:#ffebe5;color:#a5331c;padding:1px 7px;border-radius:5px;font-weight:600;font-size:0.86em}}
  .map{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px;border:1px solid #dce6ec;border-radius:12px;padding:14px;background:#f6fafc}}
  .lane{{display:grid;gap:8px;align-content:start}}
  .lane strong{{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:1px}}
  .gn{{display:grid;gap:3px;background:white;padding:10px 12px;border:1px solid #ccdae4;border-radius:10px;text-decoration:none;color:inherit;font-size:13px}}
  .signal{{background:#fff5f0;border-color:#efbeac}}.signal b{{color:#a4311d}}
  .proof b{{color:#215e85}}
  .confirmed{{background:#073f40;color:white;border-color:#073f40}}.confirmed b{{color:#93f1d8}}
  .uncertain{{background:#fff7db;color:#765114;border-color:#e5d28e}}
  .emptyGraph{{background:#fff7db;color:#765114;padding:10px;border-radius:8px;margin:0}}
</style>
</head>
<body>
<header>
  <div class="wrap">
    <h1>Level 2 Review Summary</h1>
    <div class="grow"></div>
    <span class="tag not-applied">{applied_badge}</span>
    <span class="tag {status_tag_class}">{_esc(_text(overview["incident_status"]))}</span>
    <span class="tag">{_esc(_text(overview["approval_status"]))}</span>
  </div>
</header>

<main class="wrap" data-read-only="true">
  <section class="card" id="incident-overview">
    <h2>A. Incident Overview</h2>
    <div class="stats">
      <div class="stat"><small>Incident ID</small><b>{_esc(_text(overview["incident_id"]))}</b></div>
      <div class="stat"><small>Run ID</small><b>{_esc(_text(overview["run_id"]))}</b></div>
      <div class="stat"><small>Package Version</small><b>{_esc(_text(overview["version"]))}</b></div>
      <div class="stat"><small>Incident Status</small><b>{_esc(_text(overview["incident_status"]))}</b></div>
      <div class="stat"><small>Approval Status</small><b>{_esc(_text(overview["approval_status"]))}</b></div>
    </div>
    {false_alarm_notice}
  </section>

  <section class="card" id="main-summary">
    <h2>B. Main Summary</h2>
    <div class="stats">
      <div class="stat"><small>Confidence</small><b>{_esc(summary["confidence_display"])}</b></div>
      <div class="stat"><small>Proposed Action</small><b>{_esc(_text(summary["proposed_action"]))}</b></div>
      <div class="stat"><small>Remediation State</small><b>{applied_badge}</b></div>
    </div>
    <div class="finding">
      <h3>What broke?</h3>
      <p>{_esc(_text(summary["what_broke"]))}</p>
      <h3>Why did it happen?</h3>
      <p>{_esc(_text(summary["why"]))}</p>
      <h3>Proposed action rationale</h3>
      <p>{_esc(_text(summary["rationale"]))}</p>
    </div>
    <p class="muted">Read-only summary screen. No review decision or remediation action can be executed from this view.</p>
  </section>

  <section class="card" id="uncertainties">
    <h2>C. Uncertainties</h2>
    {uncertainties_html}
  </section>

  <section class="card" id="expandable-details">
    <h2>D. Expandable Details</h2>

    <details>
      <summary>1. Exact Proposed Change and Target ({applied_badge})</summary>
      <p><strong>Target:</strong> {_esc(_text(details["target"], "None specified"))}</p>
      <p><strong>Proposal:</strong> {_esc(_text(details["proposal"], "No change proposed"))}</p>
      <p class="muted">Status: {applied_badge}</p>
    </details>

    <details>
      <summary>2. Risks ({len(details["risks"])})</summary>
      {_render_list(details["risks"], "No risks listed.")}
    </details>

    <details>
      <summary>3. Validation Steps ({len(details["validation"])})</summary>
      {_render_list(details["validation"], "No validation steps listed.")}
    </details>

    <details>
      <summary>4. Rollback Plan</summary>
      <p>{_esc(_text(details["rollback"], "No rollback plan provided."))}</p>
    </details>

    <details>
      <summary>5. Impact and Affected Components ({len(impact["affected"])})</summary>
      <h3>Affected Components</h3>
      {affected_html}
      <h3>Timeline</h3>
      {_render_list(impact["timeline"], "No timeline events recorded.")}
      <h3>Upstream</h3>
      {_render_list(impact["upstream"], "None listed.")}
      <h3>Downstream</h3>
      {_render_list(impact["downstream"], "None listed.")}
    </details>

    <details>
      <summary>6. Evidence References and Citations ({len(details["citations"])})</summary>
      <p>{_render_evidence_links([c["evidence_id"] for c in details["citations"]], evidence_index)}</p>
      {missing_refs_html}
      <h3>Evidence Records</h3>
      {evidence_details_html}
    </details>
  </section>

  <section class="card" id="evidence-graph">
    <h2>Evidence Graph</h2>
    {_render_graph_panel(view, report, evidence_index)}
  </section>
</main>
</body>
</html>
"""
