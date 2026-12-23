"""Read-only Streamlit Incident Reviewer Dashboard for SHAASTRA 2027 Level 1.

Consumes approval package JSON reports, HTML review reports, and JSONL traces
via dashboard.report_loader. Never modifies files or executes remediation.
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dashboard.report_loader import (  # noqa: E402
    IncidentBundle,
    TraceRun,
    load_all_incidents,
    load_html_report,
)

DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
DEMO_INCIDENT_IDS = {"INC-2027-DEMO"}


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any, fallback: str = "Not provided") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def _parse_confidence(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def _format_timestamp(ts: float | None) -> str:
    if ts is None or isinstance(ts, bool) or not math.isfinite(ts):
        return "Unavailable"
    try:
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        return dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    except (OSError, OverflowError, ValueError):
        return f"{ts:.3f}"


def _is_demo_bundle(bundle: IncidentBundle) -> bool:
    return bundle.incident_id in DEMO_INCIDENT_IDS


def _collect_evidence_ids(report: dict[str, Any]) -> list[str]:
    found: set[str] = set()
    rca = _as_dict(report.get("rca"))
    for entry in _as_list(rca.get("causal_chain")):
        if isinstance(entry, dict):
            for ev_id in _as_list(entry.get("evidence")):
                if ev_id not in (None, ""):
                    found.add(str(ev_id))
    for hyp in _as_list(report.get("hypotheses")):
        if isinstance(hyp, dict):
            for ev_id in _as_list(hyp.get("evidence")):
                if ev_id not in (None, ""):
                    found.add(str(ev_id))
    return sorted(found)


def _bundle_label(bundle: IncidentBundle) -> str:
    report = _as_dict(bundle.report)
    severity = _text(_as_dict(report.get("incident")).get("severity"), "unknown").upper()
    demo_tag = " [DEMO]" if _is_demo_bundle(bundle) else ""
    invalid_tag = " [INVALID]" if not bundle.is_valid else ""
    return f"{bundle.incident_id} ({severity}){demo_tag}{invalid_tag} — {bundle.package_path.name}"


def _render_sidebar() -> tuple[Path, IncidentBundle | None]:
    st.sidebar.title("Reviewer Controls")
    output_dir_text = st.sidebar.text_input(
        "Output directory",
        value=str(DEFAULT_OUTPUT_DIR),
        help="Folder containing *_approval_package.json, *_report.html, and *_trace.jsonl files.",
    )
    if st.sidebar.button("Reload reports", use_container_width=True):
        st.rerun()

    output_dir = Path(output_dir_text.strip()) if output_dir_text.strip() else DEFAULT_OUTPUT_DIR
    bundles, top_warnings = load_all_incidents(output_dir)

    for warning in top_warnings:
        st.sidebar.warning(warning)

    if not bundles:
        st.sidebar.info("No incident reports found in the selected output directory.")
        return output_dir, None

    # Key selector by package_path (always unique), even if two files share the same incident.id.
    bundle_by_path: dict[str, IncidentBundle] = {
        str(bundle.package_path): bundle for bundle in bundles
    }
    selected_path = st.sidebar.selectbox(
        "Select incident report",
        options=list(bundle_by_path.keys()),
        format_func=lambda key: _bundle_label(bundle_by_path[key]),
    )
    selected_bundle = bundle_by_path[selected_path]

    if _is_demo_bundle(selected_bundle):
        st.sidebar.warning(
            "Demonstration data: This report is a starter sample (INC-2027-DEMO), "
            "not live weather pipeline output or a verified AI diagnosis."
        )

    st.sidebar.divider()
    st.sidebar.caption(f"Reports loaded: {len(bundles)}")
    st.sidebar.caption(f"File: {selected_bundle.package_path.name}")
    st.sidebar.caption("Mode: Read-only")
    return output_dir, selected_bundle


def _render_header(bundle: IncidentBundle | None) -> None:
    st.title("Incident Reviewer Dashboard")
    st.info("Level 1 — Diagnosis Only — No Remediation Executed")

    if bundle is None:
        return

    if _is_demo_bundle(bundle):
        st.warning(
            f"`{bundle.incident_id}` is **DEMONSTRATION DATA** from the starter incident bundle. "
            "Do not treat it as live Open-Meteo / Prefect pipeline telemetry."
        )

    if bundle.schema_errors:
        with st.expander(f"Schema validation errors ({len(bundle.schema_errors)})", expanded=True):
            for err in bundle.schema_errors:
                st.error(err)

    if bundle.warnings:
        with st.expander(f"Loader warnings ({len(bundle.warnings)})", expanded=False):
            for warning in bundle.warnings:
                st.warning(warning)

    if bundle.trace.malformed_lines:
        with st.expander(
            f"Malformed JSONL trace lines skipped ({len(bundle.trace.malformed_lines)})",
            expanded=False,
        ):
            st.dataframe(bundle.trace.malformed_lines, use_container_width=True, hide_index=True)


def _render_overview(bundle: IncidentBundle, report: dict[str, Any]) -> None:
    st.header("Incident Overview")
    incident = _as_dict(report.get("incident"))
    decision = _as_dict(report.get("decision"))

    real_flag = incident.get("real")
    if real_flag is True:
        real_label = "Real signal"
    elif real_flag is False:
        real_label = "False alarm / non-real"
    else:
        real_label = "Not provided"

    if _is_demo_bundle(bundle):
        real_label = f"{real_label} (Demo sample)"

    col1, col2, col3 = st.columns(3)
    col1.metric("Incident ID", _text(incident.get("id"), bundle.incident_id))
    col2.metric("Severity", _text(incident.get("severity")).upper())
    col3.metric("Decision Status", _text(decision.get("status")))

    col4, col5, col6 = st.columns(3)
    col4.metric("Signal Classification", real_label)
    col5.metric("Domain", _text(incident.get("domain")))
    col6.metric("First Affected Component", _text(incident.get("first_component")))


def _render_rca(report: dict[str, Any]) -> None:
    st.header("Root Cause Analysis")
    rca = _as_dict(report.get("rca"))
    summary = _as_dict(report.get("summary"))

    left, right = st.columns([2, 1])
    with left:
        st.subheader("Symptom")
        st.write(_text(rca.get("symptom") or summary.get("what")))

        st.subheader("Root Cause")
        st.write(_text(rca.get("root_cause")))

        st.subheader("Summary Explanation")
        st.write(_text(summary.get("why")))
        change_text = summary.get("change")
        if change_text not in (None, ""):
            st.caption(f"Triggering change note: {change_text}")

    with right:
        st.subheader("Confidence Score")
        confidence = _parse_confidence(summary.get("confidence"))
        if confidence is not None and 0.0 <= confidence <= 1.0:
            st.metric("Confidence", f"{confidence:.2f} ({confidence * 100:.0f}%)")
            st.progress(confidence)
        elif confidence is not None:
            st.metric("Confidence", f"{confidence:.2f}")
            st.warning("Confidence value is outside the expected 0.0–1.0 range.")
        else:
            st.metric("Confidence", "Unavailable")
            st.caption("Confidence score is missing or invalid in this report.")

    st.subheader("Causal Chain")
    causal_chain = _as_list(rca.get("causal_chain"))
    if not causal_chain:
        st.info("No causal chain entries recorded.")
    else:
        for idx, step in enumerate(causal_chain, start=1):
            if isinstance(step, dict):
                claim = _text(step.get("claim"))
                ev_ids = [str(e) for e in _as_list(step.get("evidence")) if e not in (None, "")]
                ev_label = ", ".join(ev_ids) if ev_ids else "None cited"
                st.markdown(f"{idx}. **{claim}**  \n   Evidence IDs: `{ev_label}`")
            else:
                st.markdown(f"{idx}. {step}")


def _render_impact(report: dict[str, Any]) -> None:
    st.header("Impact Analysis")
    incident = _as_dict(report.get("incident"))
    blast = _as_dict(report.get("blast_radius"))

    upstream = _as_list(blast.get("upstream"))
    downstream = _as_list(blast.get("downstream"))
    grouped_alerts = _as_list(incident.get("grouped_alerts"))

    col1, col2, col3 = st.columns(3)
    with col1:
        st.subheader("Upstream Components")
        if upstream:
            for item in upstream:
                st.markdown(f"- `{item}`")
        else:
            st.caption("None listed.")

    with col2:
        st.subheader("Downstream Consumers")
        if downstream:
            for item in downstream:
                st.markdown(f"- `{item}`")
        else:
            st.caption("None listed.")

    with col3:
        st.subheader("Grouped Alerts")
        if grouped_alerts:
            for item in grouped_alerts:
                st.markdown(f"- {item}")
        else:
            st.caption("None listed.")

    st.subheader("Severity Justification")
    st.write(_text(incident.get("severity_reason")))


def _render_investigation_details(report: dict[str, Any]) -> None:
    st.header("Investigation Details")
    rca = _as_dict(report.get("rca"))
    timeline = _as_list(report.get("timeline"))
    hypotheses = _as_list(report.get("hypotheses"))
    missing_evidence = _as_list(rca.get("missing_evidence"))

    with st.expander(f"Timeline ({len(timeline)} events)", expanded=False):
        if timeline:
            rows = []
            for item in timeline:
                if isinstance(item, dict):
                    rows.append(
                        {
                            "Time": _text(item.get("time")),
                            "Event": _text(item.get("event")),
                        }
                    )
                else:
                    rows.append({"Time": "Not provided", "Event": str(item)})
            st.dataframe(rows, use_container_width=True, hide_index=True)
        else:
            st.info("No timeline events recorded.")

    with st.expander(f"Hypotheses ({len(hypotheses)})", expanded=False):
        if hypotheses:
            rows = []
            for hyp in hypotheses:
                if isinstance(hyp, dict):
                    ev_ids = [str(e) for e in _as_list(hyp.get("evidence")) if e not in (None, "")]
                    rows.append(
                        {
                            "ID": _text(hyp.get("id")),
                            "Claim": _text(hyp.get("claim")),
                            "Status": _text(hyp.get("status")),
                            "Evidence IDs": ", ".join(ev_ids) if ev_ids else "None",
                        }
                    )
                else:
                    rows.append(
                        {"ID": "—", "Claim": str(hyp), "Status": "Unknown", "Evidence IDs": "None"}
                    )
            st.dataframe(rows, use_container_width=True, hide_index=True)
        else:
            st.info("No hypotheses recorded.")

    rejected = [
        hyp
        for hyp in hypotheses
        if isinstance(hyp, dict) and str(hyp.get("status", "")).strip().lower() == "rejected"
    ]
    with st.expander(f"Rejected Hypotheses ({len(rejected)})", expanded=False):
        if rejected:
            for hyp in rejected:
                st.markdown(f"- **{_text(hyp.get('id'))}** — {_text(hyp.get('claim'))}")
        else:
            st.info("No rejected hypotheses recorded in this report.")

    evidence_ids = _collect_evidence_ids(report)
    has_evidence_payload = isinstance(report.get("evidence"), list) and bool(report.get("evidence"))
    with st.expander(f"Supporting Evidence IDs ({len(evidence_ids)})", expanded=False):
        if evidence_ids:
            st.markdown(", ".join(f"`{ev_id}`" for ev_id in evidence_ids))
        else:
            st.info("No evidence IDs cited.")
        if not has_evidence_payload:
            st.warning(
                "Full evidence payloads are unavailable in the current starter output. "
                "Only evidence IDs are recorded until MCP/agent integration supplies full items."
            )

    with st.expander(f"Missing Evidence ({len(missing_evidence)})", expanded=False):
        if missing_evidence:
            for item in missing_evidence:
                st.markdown(f"- `{item}`")
        else:
            st.info("No missing evidence items listed.")


def _render_execution_trace(bundle: IncidentBundle, report: dict[str, Any]) -> None:
    st.header("Execution Trace")
    loops = _as_list(report.get("loops"))

    st.subheader("Tool-Call Counts (from report `loops`)")
    if loops:
        loop_rows = []
        total_calls = 0
        any_call_count = False
        for item in loops:
            if isinstance(item, dict):
                count = item.get("tool_call_count")
                if isinstance(count, int) and not isinstance(count, bool):
                    total_calls += count
                    any_call_count = True
                loop_rows.append(
                    {
                        "Loop": item.get("loop", "Not provided"),
                        "Reason": _text(item.get("reason")),
                        "Tool Calls": count if count is not None else "Unavailable",
                    }
                )
            else:
                loop_rows.append({"Loop": "—", "Reason": str(item), "Tool Calls": "Unavailable"})
        st.dataframe(loop_rows, use_container_width=True, hide_index=True)
        if any_call_count:
            st.caption(f"Total recorded tool calls across loops: {total_calls}")
    else:
        st.info("No loop / tool-call metrics recorded in this report.")

    st.subheader("Trace Runs")
    trace = bundle.trace
    if not trace.exists:
        st.warning("Matching JSONL trace file is unavailable.")
        return
    if not trace.runs:
        st.warning("Trace file exists but contains no valid JSONL records.")
        return

    run_ids = list(trace.runs.keys())
    selected_run_id = st.selectbox(
        "Select trace run",
        options=run_ids,
        key=f"trace_run_{bundle.package_path}",
    )
    run: TraceRun = trace.runs[selected_run_id]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Run ID", run.run_id[:8] + ("…" if len(run.run_id) > 8 else ""))
    c2.metric("Recorded Steps", len(run.records))
    c3.metric(
        "Execution Duration",
        f"{run.duration_seconds:.3f} s" if run.duration_seconds is not None else "Unavailable",
    )
    c4.metric("Token Usage", "Unavailable")

    st.caption(
        f"Started: {_format_timestamp(run.started_at)} | Ended: {_format_timestamp(run.ended_at)}"
    )

    if run.steps:
        st.subheader("Ordered Investigation Stages")
        st.markdown(" → ".join(f"`{step}`" for step in run.steps))
    else:
        st.info("No stage names found in this trace run.")

    with st.expander(f"Raw JSONL Trace Records ({len(run.records)})", expanded=False):
        raw_lines = "\n".join(json.dumps(rec, ensure_ascii=False) for rec in run.records)
        st.code(raw_lines, language="json")


def _render_security(report: dict[str, Any]) -> None:
    st.header("Security Information")
    flags = _as_dict(report.get("flags"))

    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Injection Attempts")
        if "injection_attempts" not in flags:
            st.caption("Field not provided in report.")
        else:
            attempts = _as_list(flags.get("injection_attempts"))
            if attempts:
                for phrase in attempts:
                    st.error(f"Detected: {phrase}")
            else:
                st.success("None detected.")

    with col2:
        st.subheader("Masked Fields")
        if "masked_fields" not in flags:
            st.caption("Field not provided in report.")
        else:
            masked = flags.get("masked_fields")
            if isinstance(masked, bool):
                st.caption("Invalid value provided for masked_fields.")
            elif isinstance(masked, int):
                st.metric("Masked Secret Count", masked)
            elif masked in (None, ""):
                st.caption("Not provided.")
            else:
                st.write(str(masked))


def _render_html_report(bundle: IncidentBundle) -> None:
    st.header("Existing HTML Report")
    with st.expander("View original generated HTML report (read-only)", expanded=False):
        if not bundle.html_exists or bundle.html_path is None:
            st.info("No matching HTML report file was found for this incident.")
            return
        html_content, html_error = load_html_report(bundle.html_path)
        if html_error or html_content is None:
            st.warning(html_error or "HTML report could not be loaded.")
            return
        st.caption(f"Source file: {bundle.html_path.name}")
        components.html(html_content, height=500, scrolling=True)


def _render_remediation_note(report: dict[str, Any]) -> None:
    if "remediation" not in report or report.get("remediation") is None:
        return
    remediation = _as_dict(report.get("remediation"))
    with st.expander("Remediation Scope Note (Out of Scope for Level 1)", expanded=False):
        st.info("Remediation is proposed only and is outside Level 1 execution scope.")
        st.caption(
            f"Type: {_text(remediation.get('type'))} | "
            f"Target: {_text(remediation.get('target'))} | "
            f"Status: {_text(remediation.get('status'))}"
        )


def main() -> None:
    st.set_page_config(
        page_title="Incident Reviewer Dashboard",
        layout="wide",
    )

    _, bundle = _render_sidebar()
    _render_header(bundle)

    if bundle is None:
        st.info(
            "Select an output directory containing `*_approval_package.json` reports "
            "to inspect an incident."
        )
        return

    if bundle.report is None:
        st.error(
            f"The selected report `{bundle.package_path.name}` could not be parsed. "
            "See the loader warnings above for details."
        )
        _render_execution_trace(bundle, {})
        _render_html_report(bundle)
        return

    report = bundle.report
    _render_overview(bundle, report)
    st.divider()
    _render_rca(report)
    st.divider()
    _render_impact(report)
    st.divider()
    _render_investigation_details(report)
    st.divider()
    _render_execution_trace(bundle, report)
    st.divider()
    _render_security(report)
    st.divider()
    _render_html_report(bundle)
    _render_remediation_note(report)


if __name__ == "__main__":
    main()
