"""Read-only HTML export generator for Person 04 Level 2 approval packages.

Renders the exact approval package returned by level2.review.package() into a
standalone, escaped HTML document without modifying the package or fabricating
missing fields.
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


def _display_text(value: Any, fallback: str = "Not provided") -> str:
    if value is None:
        return fallback
    if isinstance(value, bool):
        return "Yes" if value else "No"
    text = str(value).strip()
    return text if text else fallback


def _format_value_html(value: Any, fallback: str = "Not provided") -> str:
    if value is None:
        return f'<span class="muted">{_esc(fallback)}</span>'
    if isinstance(value, (dict, list)):
        pretty = json.dumps(value, indent=2, ensure_ascii=False)
        return f"<pre>{_esc(pretty)}</pre>"
    text = str(value).strip()
    if not text:
        return f'<span class="muted">{_esc(fallback)}</span>'
    return _esc(text)


def _render_list(items: list[Any], empty_text: str = "None provided") -> str:
    if not items:
        return f'<p class="muted">{_esc(empty_text)}</p>'
    rendered = []
    for item in items:
        if isinstance(item, dict):
            rendered.append(f"<li><pre>{_esc(json.dumps(item, indent=2, ensure_ascii=False))}</pre></li>")
        else:
            rendered.append(f"<li>{_esc(item)}</li>")
    return "<ul>" + "".join(rendered) + "</ul>"


def _render_kv_table(rows: list[tuple[str, Any]]) -> str:
    body = "".join(
        f"<tr><th>{_esc(label)}</th><td>{_format_value_html(val)}</td></tr>"
        for label, val in rows
    )
    return f"<table><tbody>{body}</tbody></table>"


def _first_present(sources: list[tuple[dict[str, Any], str]]) -> Any:
    for mapping, key in sources:
        if key in mapping and mapping[key] is not None:
            val = mapping[key]
            if isinstance(val, str) and not val.strip():
                continue
            return val
    return None


def _collect_uncertainties(report: dict[str, Any], rca: dict[str, Any]) -> list[tuple[str, Any]]:
    sections: list[tuple[str, Any]] = []
    candidates = [
        ("Reported uncertainties", report.get("uncertainties")),
        ("Report missing evidence", report.get("missing_evidence")),
        ("RCA missing evidence", rca.get("missing_evidence")),
        ("Report contradictions", report.get("contradictions")),
        ("RCA contradictions", rca.get("contradictions")),
    ]
    verification = _as_dict(rca.get("verification"))
    if verification:
        candidates.append(("Verification missing evidence", verification.get("missing_evidence")))
        candidates.append(("Verification contradictions", verification.get("contradictions")))
        candidates.append(("Verification notes", verification.get("notes")))

    for label, value in candidates:
        if isinstance(value, list) and value:
            sections.append((label, value))
        elif isinstance(value, dict) and value:
            sections.append((label, value))
        elif isinstance(value, str) and value.strip():
            sections.append((label, [value]))
    return sections


def _collect_citations(
    report: dict[str, Any],
    rca: dict[str, Any],
    impact: dict[str, Any],
    advice: dict[str, Any],
) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()

    def _add_all(raw: Any) -> None:
        for item in _as_list(raw):
            if isinstance(item, str) and item.strip() and item not in seen:
                seen.add(item)
                ids.append(item)

    for step in _as_list(rca.get("causal_chain")):
        if isinstance(step, dict):
            _add_all(step.get("evidence_ids"))
    _add_all(impact.get("evidence_ids"))
    for aff in _as_list(impact.get("affected")):
        if isinstance(aff, dict):
            _add_all(aff.get("evidence_ids"))
    _add_all(advice.get("evidence_ids"))
    _add_all(report.get("evidence_ids"))
    return ids


def _render_affected(affected: list[Any]) -> str:
    if not affected:
        return '<p class="muted">None recorded</p>'
    rows = []
    for item in affected:
        if not isinstance(item, dict):
            rows.append(f"<tr><td colspan='3'>{_esc(item)}</td></tr>")
            continue
        ev_ids = _as_list(item.get("evidence_ids"))
        ev_text = ", ".join(str(x) for x in ev_ids) if ev_ids else "None cited"
        rows.append(
            "<tr>"
            f"<td>{_esc(_display_text(item.get('component')))}</td>"
            f"<td>{_esc(_display_text(item.get('status')))}</td>"
            f"<td><code>{_esc(ev_text)}</code></td>"
            "</tr>"
        )
    return (
        "<table><thead><tr><th>Component</th><th>Status</th><th>Evidence IDs</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _render_evidence_records(evidence: list[Any]) -> str:
    if not evidence:
        return '<p class="muted">No evidence records present.</p>'
    blocks = []
    for item in evidence:
        if not isinstance(item, dict):
            blocks.append(f"<li>{_esc(item)}</li>")
            continue
        ev_id = _display_text(item.get("evidence_id"), "unknown")
        source = _display_text(item.get("source"), "unknown")
        meta_parts = [f"source: {source}"]
        for key in ("run_id", "observed_at", "locator"):
            if item.get(key) not in (None, ""):
                meta_parts.append(f"{key}: {item[key]}")
        payload_json = json.dumps(item.get("payload"), indent=2, ensure_ascii=False)
        blocks.append(
            f'<div class="evidence-item">'
            f'<h4><code>{_esc(ev_id)}</code> <span class="muted">({_esc(" · ".join(meta_parts))})</span></h4>'
            f"<pre>{_esc(payload_json)}</pre>"
            f"</div>"
        )
    return "".join(blocks)


def render_readable_export(package: dict) -> str:
    """Render a standalone, HTML-escaped readable report from a Level 2 approval package.

    Does not mutate the input package or alter any nested fields.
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

    incident_id = _display_text(_first_present([(ctx, "incident_id"), (report, "incident_id")]))
    run_id = _display_text(_first_present([(ctx, "run_id"), (report, "run_id")]))
    version = package.get("version")
    report_status = _display_text(report.get("status"))
    approval_status = _display_text(package.get("approval_status"))
    applied_flag = package.get("applied")
    applied_badge = "NOT APPLIED" if applied_flag is False else f"INVALID APPLIED FLAG: {applied_flag}"

    # Diagnosis values (checked across both Level 2 handoff and RCAPackage layouts)
    what_broke = _first_present(
        [
            (report, "symptom"),
            (rca, "symptom"),
            (summary, "what"),
            (signal, "signal"),
        ]
    )
    root_cause = _first_present(
        [
            (report, "root_cause"),
            (rca, "root_cause"),
            (summary, "why"),
        ]
    )
    confidence = _first_present(
        [
            (report, "confidence"),
            (rca, "confidence"),
            (summary, "confidence"),
        ]
    )
    confidence_breakdown = rca.get("confidence_breakdown")
    uncertainties = _collect_uncertainties(report, rca)
    uncertainty_html = (
        "".join(
            f"<h3>{_esc(label)}</h3>{_render_list(val) if isinstance(val, list) else _format_value_html(val)}"
            for label, val in uncertainties
        )
        if uncertainties
        else '<p class="muted">None recorded in this package.</p>'
    )

    # Citations, trace, and usage
    cited_ids = _collect_citations(report, rca, impact, advice)
    citations_html = (
        "<p>" + ", ".join(f"<code>{_esc(cid)}</code>" for cid in cited_ids) + "</p>"
        if cited_ids
        else '<p class="muted">No evidence citations recorded.</p>'
    )
    causal_chain = _as_list(rca.get("causal_chain"))
    causal_html = ""
    if causal_chain:
        items = []
        for step in causal_chain:
            if isinstance(step, dict):
                desc = _display_text(step.get("description") or step.get("claim"))
                step_ids = ", ".join(str(x) for x in _as_list(step.get("evidence_ids"))) or "None cited"
                items.append(f"<li>{_esc(desc)} <span class='muted'>(evidence: <code>{_esc(step_ids)}</code>)</span></li>")
            else:
                items.append(f"<li>{_esc(step)}</li>")
        causal_html = "<h3>Causal Chain</h3><ol>" + "".join(items) + "</ol>"

    trace_rows: list[tuple[str, Any]] = []
    for label, source in [
        ("trace_ref (report)", report.get("trace_ref")),
        ("trace (report)", report.get("trace")),
        ("trace (ctx)", ctx.get("trace")),
        ("trace (package)", package.get("trace")),
    ]:
        if source is not None:
            trace_rows.append((label, source))
    trace_html = (
        _render_kv_table(trace_rows)
        if trace_rows
        else '<p class="muted">Not provided in this package.</p>'
    )

    usage_rows: list[tuple[str, Any]] = []
    for label, source in [
        ("usage (report)", report.get("usage")),
        ("usage (ctx)", ctx.get("usage")),
        ("usage (package)", package.get("usage")),
    ]:
        if source is not None:
            usage_rows.append((label, source))
    usage_html = (
        _render_kv_table(usage_rows)
        if usage_rows
        else '<p class="muted">Not provided in this package.</p>'
    )

    complete_json = json.dumps(package, indent=2, ensure_ascii=False, allow_nan=False)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Approval Package Review — {_esc(incident_id)}</title>
<style>
  body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; margin: 2rem auto; max-width: 980px; color: #172033; background: #f8fafc; line-height: 1.5; padding: 0 1rem; }}
  header {{ background: #ffffff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 1.25rem 1.5rem; margin-bottom: 1.25rem; }}
  section {{ background: #ffffff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 1.15rem 1.5rem; margin-bottom: 1rem; }}
  h1 {{ margin: 0 0 0.5rem 0; font-size: 1.5rem; }}
  h2 {{ margin: 0 0 0.75rem 0; font-size: 1.15rem; border-bottom: 1px solid #e2e8f0; padding-bottom: 0.4rem; }}
  h3 {{ margin: 0.9rem 0 0.35rem 0; font-size: 0.98rem; color: #334155; }}
  h4 {{ margin: 0.75rem 0 0.25rem 0; font-size: 0.92rem; }}
  .badge {{ display: inline-block; padding: 0.25rem 0.65rem; border-radius: 999px; font-weight: 700; font-size: 0.82rem; letter-spacing: 0.03em; margin-right: 0.5rem; }}
  .badge-not-applied {{ background: #fef3c7; color: #92400e; border: 1px solid #f59e0b; }}
  .badge-status {{ background: #e0f2fe; color: #075985; border: 1px solid #7dd3fc; }}
  .muted {{ color: #64748b; }}
  table {{ width: 100%; border-collapse: collapse; margin: 0.4rem 0; }}
  th, td {{ text-align: left; vertical-align: top; border: 1px solid #e2e8f0; padding: 0.45rem 0.65rem; font-size: 0.92rem; }}
  th {{ width: 28%; background: #f1f5f9; font-weight: 600; }}
  pre {{ background: #0f172a; color: #e2e8f0; padding: 0.75rem; border-radius: 6px; overflow-x: auto; font-size: 0.84rem; margin: 0.35rem 0; }}
  code {{ background: #f1f5f9; padding: 0.1rem 0.3rem; border-radius: 4px; font-size: 0.88em; }}
  details summary {{ cursor: pointer; font-weight: 600; color: #0f172a; padding: 0.25rem 0; }}
  .evidence-item {{ border-top: 1px dashed #cbd5e1; padding-top: 0.4rem; margin-top: 0.6rem; }}
</style>
</head>
<body>
<header>
  <h1>Approval Package Review: {_esc(incident_id)}</h1>
  <p>
    <span class="badge badge-not-applied">{_esc(applied_badge)}</span>
    <span class="badge badge-status">{_esc(approval_status)}</span>
  </p>
  <p class="muted">Level 2 read-only export. Human review only — no remediation is executed or applied.</p>
</header>

<section id="overview">
  <h2>1. Incident Overview</h2>
  {_render_kv_table([
      ("Incident ID", incident_id),
      ("Run ID", run_id),
      ("Package Version", version),
      ("Incident Status", report_status),
      ("Approval Status", approval_status),
      ("Review Question", ctx.get("review_question")),
      ("Signal", signal.get("signal")),
      ("Task", signal.get("task")),
      ("Signal Timestamp", signal.get("timestamp")),
  ])}
</section>

<section id="diagnosis">
  <h2>2. Diagnosis</h2>
  {_render_kv_table([
      ("What Broke", what_broke),
      ("Root Cause", root_cause),
      ("Confidence", confidence),
  ])}
  {f"<h3>Confidence Breakdown</h3>{_format_value_html(confidence_breakdown)}" if confidence_breakdown is not None else ""}
  <h3>Uncertainties &amp; Missing Report Context</h3>
  {uncertainty_html}
  {causal_html}
</section>

<section id="impact">
  <h2>3. Impact</h2>
  <h3>Timeline</h3>
  {_render_list(_as_list(impact.get("timeline")), "No timeline entries recorded.")}
  <h3>Upstream Dependencies</h3>
  {_render_list(_as_list(impact.get("upstream")), "None recorded.")}
  <h3>Downstream Dependencies</h3>
  {_render_list(_as_list(impact.get("downstream")), "None recorded.")}
  <h3>Affected Components</h3>
  {_render_affected(_as_list(impact.get("affected")))}
  <h3>Missing Information</h3>
  {_render_list(_as_list(impact.get("missing")), "None recorded.")}
</section>

<section id="proposed-action">
  <h2>4. Proposed Action</h2>
  {_render_kv_table([
      ("Action", advice.get("action")),
      ("Target", advice.get("target")),
      ("Proposal", advice.get("proposal")),
      ("Review question", ctx.get("review_question")),
      ("Rationale", advice.get("rationale")),
  ])}
</section>

<section id="safety-recovery">
  <h2>5. Safety and Recovery</h2>
  <p><span class="badge badge-not-applied">{_esc(applied_badge)}</span> Proposed changes are informational only and have not been applied.</p>
  <h3>Risks</h3>
  {_render_list(_as_list(advice.get("risks")), "None listed.")}
  <h3>Expected Impact of Action</h3>
  {_render_list(_as_list(advice.get("impact")), "None listed.")}
  <h3>Validation Steps</h3>
  {_render_list(_as_list(advice.get("validation")), "None listed.")}
  <h3>Rollback Plan</h3>
  <p>{_format_value_html(advice.get("rollback"))}</p>
</section>

<section id="evidence-trace">
  <h2>6. Evidence and Trace</h2>
  <h3>Referenced Evidence IDs / Citations</h3>
  {citations_html}
  <h3>Evidence Records</h3>
  {_render_evidence_records(_as_list(report.get("evidence")))}
  <h3>Trace Information</h3>
  {trace_html}
  <h3>Usage Information</h3>
  {usage_html}
</section>

<section id="complete-package">
  <h2>7. Complete Package Data</h2>
  <details>
    <summary>Expand full original approval package (JSON)</summary>
    <pre>{_esc(complete_json)}</pre>
  </details>
</section>
</body>
</html>
"""
