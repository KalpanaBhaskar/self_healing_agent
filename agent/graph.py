"""LangGraph investigation workflow for Person 03 (AI Investigation and Diagnosis).

Genuine stateful graph with conditional routing, bounded investigation loops,
re-evaluation loops, false-alarm short-circuiting, and SQLite checkpointing.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from agent.analysis import (
    assess_severity,
    build_dependency_graph,
    compare_failed_vs_healthy,
    compute_confidence,
    detect_contradictions,
    downstream_consumers,
    evidence_to_text,
    extract_error_features,
    group_related_alerts,
    identify_first_affected_component,
    normalize_component,
    reconstruct_timeline,
)
from agent.config import AgentConfig
from agent.evidence_client import GuardedEvidenceClient
from agent.llm import ModelProvider
from agent.memory import SQLiteMemoryStore
from agent.playbooks import PlaybookRegistry
from agent.security import ReadOnlyViolationError
from agent.state import (
    IncidentSignal,
    InvestigationState,
    RCADetails,
    RCAPackage,
    utc_now_iso,
)
from agent.tracing import TraceLogger


@dataclass
class GraphDependencies:
    """Non-serializable runtime dependencies injected into graph nodes via closure."""

    config: AgentConfig
    evidence_client: GuardedEvidenceClient
    model: ModelProvider
    playbooks: PlaybookRegistry
    trace: TraceLogger
    memory: SQLiteMemoryStore | None = None


def _tool_key(name: str, args: dict[str, Any]) -> str:
    return f"{name}:{json.dumps(args, sort_keys=True)}"


def _add_evidence_records(
    existing: list[dict[str, Any]],
    new_records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    seen = {
        (ev.get("source"), ev.get("run_id"), ev.get("locator"))
        for ev in existing
    }
    merged = list(existing)
    for rec in new_records:
        key = (rec.get("source"), rec.get("run_id"), rec.get("locator"))
        if key not in seen:
            seen.add(key)
            merged.append(rec)
    return merged


def _record_missing(
    existing: list[dict[str, Any]],
    tool: str,
    args: dict[str, Any],
    reason: str | None,
) -> list[dict[str, Any]]:
    if not reason:
        return existing
    merged = [m for m in existing if not (m.get("tool") == tool and m.get("run_id") == args.get("run_id"))]
    merged.append(
        {
            "tool": tool,
            "run_id": args.get("run_id"),
            "reason": reason,
        }
    )
    return merged


def _clear_missing_if_found(
    existing: list[dict[str, Any]],
    tool: str,
    run_id: Any,
) -> list[dict[str, Any]]:
    return [m for m in existing if not (m.get("tool") == tool and m.get("run_id") == run_id)]


def _extract_dep_shas(evidence: list[dict[str, Any]], run_id: str) -> tuple[str | None, str | None]:
    for ev in reversed(evidence):
        if ev.get("source") == "deployment_metadata" and ev.get("run_id") == run_id:
            payload = ev.get("payload") or {}
            return payload.get("base_sha"), payload.get("deployed_sha")
    return None, None


def _build_competing_hypotheses(
    playbook: dict[str, Any],
    failure_class: str,
    playbooks: PlaybookRegistry,
) -> list[dict[str, Any]]:
    """Build 3-5 competing hypotheses from the selected playbook plus cross-class alternatives."""
    hypotheses: list[dict[str, Any]] = []
    idx = 1

    for cause in (playbook.get("possible_causes") or [])[:3]:
        hypotheses.append(
            {
                "hypothesis_id": f"H{idx:02d}",
                "cause_id": cause.get("id", f"cause_{idx}"),
                "failure_class": failure_class,
                "statement": cause.get("statement", ""),
                "required_evidence": list(cause.get("required_evidence") or ["get_task_logs"]),
                "supporting_conditions": list(playbook.get("supporting_conditions") or [])[:3],
                "rejection_conditions": list(playbook.get("rejection_conditions") or [])[:3],
                "status": "open",
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [],
                "missing_evidence_tools": [],
                "score": 0.0,
                "reasoning": "",
            }
        )
        idx += 1

    # Add competing cross-class explanations so the agent genuinely tests and rejects alternatives.
    cross_candidates = [
        (
            "api_rate_limit_dependency",
            "alt_upstream_api_outage",
            "Upstream external API outage, timeout, or HTTP 429 rate limit prevented valid data ingestion.",
            ["get_task_logs", "get_raw_response"],
        ),
        (
            "data_quality_source_anomaly",
            "alt_source_payload_anomaly",
            "Upstream source payload omitted a required field or returned corrupted values without code changes.",
            ["get_task_logs", "get_raw_response"],
        ),
        (
            "sql_transformation_error",
            "alt_sql_error",
            "Database transformation query failed due to invalid SQL syntax or expression.",
            ["get_task_logs"],
        ),
        (
            "auth_permissions_connectivity",
            "alt_permission_denied",
            "Database role permissions or authentication credentials blocked execution.",
            ["get_task_logs"],
        ),
    ]
    for cls_name, cause_id, stmt, req_ev in cross_candidates:
        if len(hypotheses) >= 5:
            break
        if cls_name == failure_class:
            continue
        if any(h.get("cause_id") == cause_id for h in hypotheses):
            continue
        alt_pb = playbooks.get(cls_name)
        hypotheses.append(
            {
                "hypothesis_id": f"H{idx:02d}",
                "cause_id": cause_id,
                "failure_class": cls_name,
                "statement": stmt,
                "required_evidence": req_ev,
                "supporting_conditions": list(alt_pb.supporting_conditions[:2]),
                "rejection_conditions": list(alt_pb.rejection_conditions[:2]),
                "status": "open",
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [],
                "missing_evidence_tools": [],
                "score": 0.0,
                "reasoning": "",
            }
        )
        idx += 1

    return hypotheses[:5]


def _evaluate_hypothesis(
    hyp: dict[str, Any],
    comparison: dict[str, Any],
    evidence: list[dict[str, Any]],
    missing_evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate a single competing hypothesis objectively against retrieved evidence."""
    updated = dict(hyp)
    cls_name = str(hyp.get("failure_class") or "")
    cause_id = str(hyp.get("cause_id") or "")
    feats = comparison.get("failed_error_features") or {}
    failed_http = comparison.get("failed_http_status")
    keys_removed = comparison.get("keys_removed_from_source") or []

    log_id = comparison.get("failed_log_evidence_id")
    raw_id = comparison.get("failed_raw_evidence_id")
    dep_id = comparison.get("failed_dep_evidence_id")
    diff_id = comparison.get("diff_evidence_id")
    h_raw_id = comparison.get("healthy_raw_evidence_id")

    missing_tools = {m.get("tool") for m in missing_evidence if m.get("run_id") in {comparison.get("failed_run_id"), None}}
    if not dep_id:
        missing_tools.add("get_deployed_version")
    if not raw_id:
        missing_tools.add("get_raw_response")

    sup: list[str] = []
    con: list[str] = []
    miss: list[str] = [t for t in hyp.get("required_evidence", []) if t in missing_tools]
    status = "open"
    score = 0.0
    reasoning = ""

    def _add(lst: list[str], *ids: str | None) -> None:
        for i in ids:
            if i and i not in lst:
                lst.append(i)

    if not log_id:
        status = "inconclusive"
        score = 0.1
        reasoning = "Cannot verify or rule out hypothesis because core task log evidence is missing."
    elif cls_name == "api_rate_limit_dependency":
        if feats.get("api_rate_limit") or failed_http == 429 or feats.get("api_timeout_or_5xx") or (failed_http is not None and failed_http >= 500):
            _add(sup, log_id, raw_id)
            status = "supported"
            score = 0.92
            reasoning = f"Task logs/raw response confirm upstream API error (HTTP {failed_http or 'timeout/429'})."
        elif failed_http == 200:
            _add(con, raw_id, h_raw_id)
            status = "rejected"
            score = 0.05
            reasoning = "Rejected: raw API response returned HTTP 200 OK with no rate-limit or timeout error."
        elif feats.get("sql_error") or feats.get("python_exception") or feats.get("permission_error") or feats.get("schema_error"):
            _add(con, log_id)
            status = "rejected"
            score = 0.08
            reasoning = "Rejected: failure occurred in downstream internal execution rather than external API fetch."
        else:
            status = "inconclusive"
            score = 0.3
            reasoning = "Upstream API status could not be confirmed from available evidence."

    elif cls_name == "data_quality_source_anomaly":
        if keys_removed or feats.get("validation_error"):
            _add(sup, log_id, raw_id, h_raw_id)
            status = "supported"
            score = 0.9
            reasoning = (
                f"Evidence shows anomalous/missing source data"
                + (f" (removed fields: {keys_removed})." if keys_removed else " failing validation checks.")
            )
        elif failed_http == 200 and not keys_removed and (comparison.get("diff_modifies_missing_key") or feats.get("sql_error")):
            _add(con, raw_id, h_raw_id, diff_id)
            status = "rejected"
            score = 0.05
            reasoning = "Rejected: raw API payload matches healthy baseline fields intact; defect is internal."
        elif failed_http == 200 and not keys_removed and feats.get("python_exception") == "KeyError":
            _add(con, raw_id, h_raw_id)
            status = "rejected"
            score = 0.1
            reasoning = "Rejected: raw API payload returned HTTP 200 with baseline fields present."
        elif not raw_id:
            status = "inconclusive"
            score = 0.3
            reasoning = "Raw API response missing; cannot verify whether source payload was valid or defective."
        else:
            _add(con, log_id)
            status = "rejected"
            score = 0.15
            reasoning = "No data-quality or validation rejection found in retrieved evidence."

    elif cls_name == "sql_transformation_error":
        if feats.get("sql_error"):
            _add(sup, log_id)
            if raw_id and failed_http == 200:
                _add(sup, raw_id)
            if dep_id and diff_id and comparison.get("diff_modifies_sql"):
                _add(sup, dep_id, diff_id)
                score = 0.95
                reasoning = "Task log confirms SQL execution error; raw API is healthy; commit diff modifies SQL query."
            elif dep_id:
                _add(sup, dep_id)
                score = 0.8
                reasoning = "Task log confirms SQL execution error under recorded deployed version (diff unavailable)."
            else:
                score = 0.7
                reasoning = "Task log confirms SQL execution error, but deployment metadata is missing (cannot blame commit)."
            status = "supported"
        else:
            _add(con, log_id)
            status = "rejected"
            score = 0.05
            reasoning = "Rejected: logs do not report any SQL syntax, cast, or query execution error."

    elif cls_name == "framework_app_code_defect":
        if cause_id == "upstream_payload_rename":
            if keys_removed:
                _add(sup, log_id, raw_id, h_raw_id)
                status = "supported"
                score = 0.88
                reasoning = f"Baseline comparison confirms upstream payload removed field(s): {keys_removed}."
            elif failed_http == 200 and comparison.get("baseline_available"):
                _add(con, raw_id, h_raw_id)
                status = "rejected"
                score = 0.06
                reasoning = "Rejected: raw payload retained the exact same keys as the healthy baseline run."
            else:
                status = "inconclusive"
                score = 0.25
                reasoning = "Insufficient baseline/raw evidence to confirm or exclude upstream payload rename."
        elif feats.get("python_exception"):
            _add(sup, log_id)
            if failed_http == 200:
                _add(sup, raw_id, h_raw_id)
            if dep_id and diff_id and comparison.get("diff_modifies_missing_key"):
                _add(sup, dep_id, diff_id)
                score = 0.96
                reasoning = (
                    f"Logs show {feats['python_exception']}('{feats.get('missing_key')}'), raw API returned HTTP 200 "
                    f"with baseline fields intact, and deployed commit diff changed the referenced key."
                )
            elif dep_id:
                _add(sup, dep_id)
                score = 0.78
                reasoning = (
                    f"Logs show {feats['python_exception']} while raw API is valid; commit diff unavailable to confirm changed lines."
                )
            else:
                score = 0.68
                reasoning = (
                    f"Logs show {feats['python_exception']} against valid raw response; deployment evidence missing, so no commit blamed."
                )
            status = "supported"
        else:
            _add(con, log_id)
            status = "rejected"
            score = 0.08
            reasoning = "Rejected: logs do not report a Python/application code exception."

    elif cls_name == "schema_contract_change":
        if feats.get("schema_error"):
            _add(sup, log_id)
            if raw_id and failed_http == 200:
                _add(sup, raw_id)
            status = "supported"
            score = 0.9
            reasoning = "Logs report undefined/missing column or schema contract mismatch."
        else:
            _add(con, log_id)
            status = "rejected"
            score = 0.06
            reasoning = "Rejected: logs show no schema drift, undefined column, or table contract error."

    elif cls_name == "auth_permissions_connectivity":
        if feats.get("permission_error"):
            _add(sup, log_id)
            status = "supported"
            score = 0.92
            reasoning = "Logs confirm permission denied, insufficient privilege, or authentication failure."
        else:
            _add(con, log_id)
            status = "rejected"
            score = 0.05
            reasoning = "Rejected: logs contain no permission, authorization, or credential error."

    elif cls_name == "infra_config_change":
        if feats.get("connection_refused"):
            _add(sup, log_id)
            status = "supported"
            score = 0.88
            reasoning = "Logs confirm connection refusal or infrastructure/resource unavailability."
        else:
            _add(con, log_id)
            status = "rejected"
            score = 0.08
            reasoning = "Rejected: logs do not indicate connection refusal or stopped dependency."

    elif cls_name == "gcp_service_degradation":
        if feats.get("gcp_error"):
            _add(sup, log_id)
            status = "inconclusive"
            score = 0.55
            reasoning = (
                "Logs mention cloud/GCP error, but authorized cloud logs/audit events are unavailable locally to confirm root cause."
            )
        else:
            _add(con, log_id)
            status = "rejected"
            score = 0.05
            reasoning = "Rejected: no GCP service error observed in retrieved logs."

    elif cls_name == "data_pipeline_failure":
        if feats.get("pipeline_worker_error"):
            _add(sup, log_id)
            status = "supported"
            score = 0.86
            reasoning = "Logs confirm stalled/missed execution or lost worker."
        elif feats.get("sql_error") or feats.get("python_exception") or feats.get("permission_error"):
            _add(con, log_id)
            status = "rejected"
            score = 0.1
            reasoning = "Rejected: worker ran the task; failure stemmed from an explicit code/SQL/permission error."
        else:
            status = "inconclusive"
            score = 0.3
            reasoning = "Generic pipeline failure requires additional orchestration evidence."

    else:
        # generic_fallback: stay honest and evidence-driven.
        if cause_id == "execution_or_code_change" and (dep_id or diff_id):
            _add(sup, log_id, dep_id, diff_id)
            status = "inconclusive"
            score = 0.5
            reasoning = "Deployment change exists alongside failure, but unseen failure class lacks specialized confirmation."
        elif cause_id == "upstream_or_data_anomaly" and raw_id and (failed_http != 200 or keys_removed):
            _add(sup, raw_id)
            status = "supported"
            score = 0.72
            reasoning = "Raw response deviates from healthy baseline despite unseen failure class."
        else:
            _add(sup, log_id)
            status = "inconclusive"
            score = 0.35
            reasoning = "Insufficient specialized evidence to confirm or reject this hypothesis for an unseen failure class."

    updated.update(
        {
            "status": status,
            "supporting_evidence_ids": sup,
            "contradicting_evidence_ids": con,
            "missing_evidence_tools": miss,
            "score": round(score, 2),
            "reasoning": reasoning,
        }
    )
    return updated


def build_investigation_graph(deps: GraphDependencies):
    """Build the uncompiled LangGraph StateGraph for Person 03 RCA investigation."""
    dep_graph = build_dependency_graph(deps.config.pipeline_topology)

    async def triage_node(state: InvestigationState) -> dict[str, Any]:
        raw = state["raw_signal"]
        # Validate and normalize signal structure (Team_Work_Split p.6 alert_id -> incident_id mapping supported).
        normalized = dict(raw)
        normalized.setdefault("incident_id", normalized.get("alert_id") or f"INC-{normalized.get('run_id', 'UNKNOWN')}")
        normalized.setdefault("signal", "task_failure")
        normalized.setdefault("timestamp", utc_now_iso())
        sig = IncidentSignal.model_validate(normalized)

        grouped = group_related_alerts(sig.model_dump())
        affected_task = sig.task or "transform"
        affected_comp = normalize_component(affected_task, sig.signal)
        consumers = downstream_consumers(dep_graph, affected_comp)

        evidence = list(state.get("evidence") or [])
        missing_evidence = list(state.get("missing_evidence") or [])
        executed = list(state.get("executed_tool_calls") or [])
        attempted = list(state.get("attempted_tool_keys") or [])

        # Check preliminary false alarm indicators from signal text itself.
        sig_low = sig.signal.lower()
        is_false_alarm = False
        false_alarm_reason: str | None = None
        if any(tok in sig_low for tok in ("false_alarm", "healthy", "recovered", "heartbeat_ok", "no_anomaly")):
            is_false_alarm = True
            false_alarm_reason = f"Signal '{sig.signal}' indicates healthy/recovered state rather than an active failure."

        # Perform one bounded preliminary task-log read during triage to verify whether the run genuinely failed.
        log_args = {"run_id": sig.run_id, "task": affected_task}
        key = _tool_key("get_task_logs", log_args)
        if not is_false_alarm and key not in attempted:
            attempted.append(key)
            try:
                res = await deps.evidence_client.call_tool("get_task_logs", log_args)
                recs = res.get("records") or []
                evidence = _add_evidence_records(evidence, recs)
                executed.append({"tool": "get_task_logs", "args": log_args, "records_count": len(recs)})
                if res.get("missing_reason"):
                    missing_evidence = _record_missing(missing_evidence, "get_task_logs", log_args, res.get("missing_reason"))
                else:
                    missing_evidence = _clear_missing_if_found(missing_evidence, "get_task_logs", sig.run_id)
                # Inspect retrieved log to catch healthy baseline / transient false-alarm alerts!
                for rec in recs:
                    payload = rec.get("payload") or {}
                    status_str = str(payload.get("status") or "").lower()
                    log_text = str(payload.get("log_text") or "")
                    feats = extract_error_features(log_text)
                    explicit_false = bool(payload.get("false_alarm")) or "transient retry recovered" in log_text.lower()
                    if sig.signal not in ("stale_data", "volume_anomaly", "value_anomaly", "slow_run", "duplicate_delivery", "silent_failure") and status_str == "success" and not feats["has_error"] and not payload.get("conflict_flag"):
                        is_false_alarm = True
                        false_alarm_reason = (
                            f"Alert '{sig.signal}' fired for run '{sig.run_id}', but task log "
                            f"({rec.get('evidence_id')}) confirms status='success' with no errors."
                        )
                    elif explicit_false and status_str == "success":
                        is_false_alarm = True
                        false_alarm_reason = (
                            f"Task log ({rec.get('evidence_id')}) shows transient retry recovered cleanly."
                        )
            except ReadOnlyViolationError:
                pass

        severity, sev_reason, breached = assess_severity(
            signal_name=sig.signal,
            affected_component=affected_comp,
            consumers=consumers,
            consumer_criticality=deps.config.consumer_criticality,
            freshness_lag_minutes=sig.freshness_lag_minutes,
            freshness_sla_minutes=deps.config.freshness_sla_minutes,
            is_false_alarm=is_false_alarm,
        )

        deps.trace.log_event(
            stage="triage",
            event_type="triage_completed",
            incident_id=sig.incident_id,
            grouped_alert_count=len(grouped),
            affected_task=affected_task,
            affected_component=affected_comp,
            severity=severity,
            severity_justification=sev_reason,
            is_false_alarm=is_false_alarm,
            false_alarm_reason=false_alarm_reason,
        )

        return {
            "incident": sig.model_dump(),
            "incident_id": sig.incident_id,
            "grouped_alerts": grouped,
            "affected_task": affected_task,
            "affected_component": affected_comp,
            "affected_consumers": consumers,
            "freshness_breached": breached,
            "severity": severity,
            "severity_justification": sev_reason,
            "is_false_alarm": is_false_alarm,
            "false_alarm_reason": false_alarm_reason,
            "healthy_baseline_run_id": sig.healthy_run_id,
            "evidence": evidence,
            "missing_evidence": missing_evidence,
            "executed_tool_calls": executed,
            "attempted_tool_keys": attempted,
            "tool_call_count": deps.evidence_client.tool_call_count,
            "tool_calls_denied": deps.evidence_client.denied_count,
            "security_flags": [f.model_dump() for f in deps.evidence_client.security_flags],
            "round_number": state.get("round_number", 1),
            "re_evaluation_count": state.get("re_evaluation_count", 0),
        }

    async def classify_node(state: InvestigationState) -> dict[str, Any]:
        sig = state["incident"]
        ev_text = evidence_to_text(state.get("evidence") or [], run_id=sig.get("run_id"))
        sig_text = f"{sig.get('signal', '')} {sig.get('task', '')} {json.dumps(sig.get('metadata', {}))}"

        llm_cls, pt, ct = await deps.model.classify(
            signal=sig,
            evidence_text=ev_text,
            playbook_summary=deps.playbooks.summary_text(),
        )
        deps.trace.record_llm_usage("classify", pt, ct, "classify_incident")

        explicit_hint = llm_cls.get("failure_class")
        pb, score, reason, alts = deps.playbooks.match_best(
            signal_text=sig_text,
            evidence_text=ev_text,
            explicit_hint=explicit_hint,
        )

        deps.trace.log_event(
            stage="classify",
            event_type="failure_classified",
            failure_class=pb.failure_class,
            domain=pb.domain,
            match_score=score,
            reasoning=reason,
            alternative_classes=alts,
        )

        return {
            "failure_class": pb.failure_class,
            "domain": pb.domain,
            "classification_reasoning": reason,
            "alternative_classes": alts,
        }

    async def select_playbook_node(state: InvestigationState) -> dict[str, Any]:
        cls_name = state.get("failure_class") or "generic_fallback"
        pb = deps.playbooks.get(cls_name)
        deps.trace.log_event(
            stage="select_playbook",
            event_type="playbook_selected",
            playbook_name=pb.failure_class,
            required_evidence=pb.required_evidence,
            optional_evidence=pb.optional_evidence,
        )
        return {
            "playbook_name": pb.failure_class,
            "playbook": pb.model_dump(),
        }

    async def generate_hypotheses_node(state: InvestigationState) -> dict[str, Any]:
        pb = state.get("playbook") or deps.playbooks.to_dict("generic_fallback")
        cls_name = state.get("failure_class") or "generic_fallback"
        hypotheses = _build_competing_hypotheses(pb, cls_name, deps.playbooks)

        similar: list[dict[str, Any]] = []
        if deps.memory is not None:
            sig = state["incident"]
            query = f"{cls_name} {sig.get('signal', '')} {state.get('affected_task', '')}"
            similar = deps.memory.search_similar_incidents(query, limit=3)

        deps.trace.record_hypotheses("generate_hypotheses", "hypotheses_created", hypotheses)
        if similar:
            deps.trace.log_event(
                stage="generate_hypotheses",
                event_type="similar_incidents_retrieved",
                count=len(similar),
                incident_ids=[s.get("incident_id") for s in similar],
            )
        return {"hypotheses": hypotheses}

    async def plan_investigation_node(state: InvestigationState) -> dict[str, Any]:
        sig = state["incident"]
        run_id = sig["run_id"]
        task = state.get("affected_task") or "transform"
        city = sig.get("city")
        attempted = set(state.get("attempted_tool_keys") or [])
        evidence = list(state.get("evidence") or [])
        round_num = int(state.get("round_number", 1))
        healthy_id = state.get("healthy_baseline_run_id")

        planned: list[dict[str, Any]] = []

        def _schedule(tool: str, args: dict[str, Any], purpose: str) -> None:
            k = _tool_key(tool, args)
            if k not in attempted and all(_tool_key(p["tool"], p["args"]) != k for p in planned):
                planned.append({"tool": tool, "args": args, "purpose": purpose})

        # Core required evidence for the failing run.
        _schedule("get_task_logs", {"run_id": run_id, "task": task}, "Inspect failing task execution logs")
        _schedule("get_raw_response", {"run_id": run_id, "city": city}, "Inspect original upstream API payload")
        _schedule("get_deployed_version", {"run_id": run_id}, "Check deployed Git SHA for the failing run")

        if sig.get("run_id") and getattr(deps.evidence_client, "platform_tools", False):
            for tool in ("get_metrics","get_quality_results","get_schema_history","get_sql_errors"):
                _schedule(tool, {"run_id":run_id}, "Cross-check the run against operational records")

        # Discover a healthy baseline run if not provided explicitly in signal.
        if not healthy_id:
            _schedule("get_pipeline_runs", {"limit": 10}, "Locate a recent healthy baseline run for comparison")

        # If deployment evidence already yielded SHAs, schedule commit diff in this round.
        base_sha, deployed_sha = _extract_dep_shas(evidence, run_id)
        if base_sha and deployed_sha and base_sha != deployed_sha:
            _schedule(
                "get_commit_diff",
                {"base_sha": base_sha, "deployed_sha": deployed_sha},
                "Inspect code diff between base and deployed commits",
            )

        # Schedule healthy baseline evidence fetches when a baseline run ID is known.
        if healthy_id and healthy_id != run_id:
            _schedule("get_task_logs", {"run_id": healthy_id, "task": task}, "Compare against healthy baseline logs")
            _schedule("get_raw_response", {"run_id": healthy_id, "city": city}, "Compare against healthy baseline API response")
            _schedule("get_deployed_version", {"run_id": healthy_id}, "Compare deployed version against healthy baseline")

        deps.trace.log_event(
            stage="plan_investigation",
            event_type="investigation_planned",
            round_number=round_num,
            planned_calls=[{"tool": p["tool"], "args": p["args"], "purpose": p["purpose"]} for p in planned],
        )
        return {"planned_tool_calls": planned}

    async def collect_evidence_node(state: InvestigationState) -> dict[str, Any]:
        sig = state["incident"]
        run_id = sig["run_id"]
        planned = list(state.get("planned_tool_calls") or [])
        attempted = list(state.get("attempted_tool_keys") or [])
        executed = list(state.get("executed_tool_calls") or [])
        evidence = list(state.get("evidence") or [])
        missing = list(state.get("missing_evidence") or [])
        healthy_id = state.get("healthy_baseline_run_id")
        start_mono = float(state.get("start_time_monotonic") or time.monotonic())
        budget_exhausted = False
        stop_reason: str | None = None

        for call in planned:
            if time.monotonic() - start_mono >= deps.config.budget.wall_clock_seconds:
                budget_exhausted = True
                stop_reason = f"Wall-clock budget ({deps.config.budget.wall_clock_seconds:.0f}s) reached."
                break
            if deps.evidence_client.tool_call_count >= deps.config.budget.max_tool_calls:
                budget_exhausted = True
                stop_reason = f"Tool-call budget ({deps.config.budget.max_tool_calls}) reached."
                break

            tool = call["tool"]
            args = call["args"]
            k = _tool_key(tool, args)
            if k in attempted:
                continue
            attempted.append(k)

            try:
                res = await deps.evidence_client.call_tool(tool, args)
            except ReadOnlyViolationError as exc:
                executed.append({"tool": tool, "args": args, "denied": True, "reason": str(exc)})
                continue

            recs = res.get("records") or []
            evidence = _add_evidence_records(evidence, recs)
            executed.append(
                {
                    "tool": tool,
                    "args": args,
                    "records_count": len(recs),
                    "missing_reason": res.get("missing_reason"),
                }
            )
            if res.get("missing_reason"):
                missing = _record_missing(missing, tool, args, res.get("missing_reason"))
            else:
                missing = _clear_missing_if_found(missing, tool, args.get("run_id"))

            # Expand only from the failing run's retrieved metadata. Appended calls
            # pass through the same budget, allowlist, masking and trace as all others.
            if getattr(deps.evidence_client, "platform_tools", False) and recs:
                def follow(name, params, purpose):
                    if _tool_key(name, params) not in attempted:
                        planned.append(dict(tool=name, args=params, purpose=purpose))
                data = recs[0]["payload"]
                if tool == "get_deployed_version" and args.get("run_id") == run_id:
                    if any(e["run_id"] == run_id and e["source"] == "prefect_logs"
                           and e["payload"].get("application_frame") for e in evidence):
                        follow("get_runtime_location", {"run_id":run_id}, "Verify traceback against deployed source")
                    follow("get_recent_commits", {"run_id":run_id}, "Inspect history rooted at deployment")
                    if data.get("base_sha"):
                        follow("get_last_healthy_version", {"run_id":run_id}, "Confirm healthy revision")
                        follow("get_changed_files", {"run_id":run_id}, "Identify changed pipeline files")
                if tool == "get_runtime_location":
                    follow("get_file_content", {"run_id":run_id,"path":data["path"],"line":data["line"]},
                           "Inspect the failing source line")
                if tool == "get_changed_files":
                    paths = data.get("files", [])
                    if data["base_sha"] != data["deployed_sha"]:
                        pair = {k:data[k] for k in ("base_sha","deployed_sha")}
                        follow("get_commit_diff", pair, "Read scoped changes between verified revisions")
                    if any(p.endswith((".yaml",".yml",".toml","/Dockerfile")) for p in paths):
                        follow("get_config_changes", {"run_id":run_id}, "Review configuration changes")
                    path = next((p for p in paths if p.endswith((".py",".sql"))),None)
                    if path and not any(e["source"] == "code_location" for e in evidence):
                        follow("get_file_content", {"run_id":run_id,"path":path}, "Read a changed source file")

                if tool == "get_file_content" and data["path"].endswith(".py"):
                    definition = re.search(r"(?m)^\s*(?:async )?(?:def|class) (\w+)", data["excerpt"])
                    if definition:
                        follow("find_symbol", {"run_id":run_id,"path":data["path"],
                                                "symbol":definition.group(1)}, "Locate the retrieved definition")

            # Dynamically discover a healthy baseline run from get_pipeline_runs without hardcoding IDs.
            if tool == "get_pipeline_runs" and not healthy_id:
                for rec in recs:
                    p = rec.get("payload") or {}
                    cand_id = str(p.get("run_id") or rec.get("run_id") or "")
                    if cand_id and cand_id != run_id and str(p.get("status") or "").lower() == "success":
                        healthy_id = cand_id
                        break

        return {
            "evidence": evidence,
            "missing_evidence": missing,
            "executed_tool_calls": executed,
            "attempted_tool_keys": attempted,
            "healthy_baseline_run_id": healthy_id,
            "tool_call_count": deps.evidence_client.tool_call_count,
            "tool_calls_denied": deps.evidence_client.denied_count,
            "security_flags": [f.model_dump() for f in deps.evidence_client.security_flags],
            "budget_exhausted": budget_exhausted,
            "budget_stop_reason": stop_reason,
        }

    async def test_hypotheses_node(state: InvestigationState) -> dict[str, Any]:
        sig = state["incident"]
        failed_run_id = sig["run_id"]
        healthy_id = state.get("healthy_baseline_run_id")
        evidence = list(state.get("evidence") or [])
        missing = list(state.get("missing_evidence") or [])

        comparison = compare_failed_vs_healthy(evidence, failed_run_id, healthy_id)

        # Re-check playbook classification now that richer evidence (logs/raw/diff) is available.
        ev_text = evidence_to_text(evidence, run_id=failed_run_id)
        sig_text = f"{sig.get('signal', '')} {sig.get('task', '')}"
        pb, score, reason, alts = deps.playbooks.match_best(sig_text, ev_text)
        failure_class = state.get("failure_class") or "generic_fallback"
        domain = state.get("domain") or "unknown"
        playbook_dict = state.get("playbook") or {}
        if pb.failure_class != failure_class and score >= 3.0:
            failure_class = pb.failure_class
            domain = pb.domain
            playbook_dict = pb.model_dump()
            deps.trace.log_event(
                stage="test_hypotheses",
                event_type="classification_refined",
                new_failure_class=failure_class,
                reason=reason,
            )

        evaluated = [
            _evaluate_hypothesis(h, comparison, evidence, missing)
            for h in (state.get("hypotheses") or [])
        ]
        # Sort strongest supported hypothesis first.
        status_rank = {"supported": 0, "inconclusive": 1, "open": 2, "rejected": 3}
        evaluated.sort(key=lambda h: (status_rank.get(h.get("status", "open"), 9), -float(h.get("score", 0.0))))

        contradictions = detect_contradictions(evidence, sig, comparison, failure_class)

        deps.trace.record_hypotheses("test_hypotheses", "hypotheses_evaluated", evaluated)
        if contradictions:
            deps.trace.log_event(
                stage="test_hypotheses",
                event_type="contradictions_detected",
                contradictions=contradictions,
            )

        return {
            "failure_class": failure_class,
            "domain": domain,
            "playbook_name": playbook_dict.get("failure_class", failure_class),
            "playbook": playbook_dict,
            "run_comparison": comparison,
            "hypotheses": evaluated,
            "contradictions": contradictions,
        }

    async def reconstruct_timeline_node(state: InvestigationState) -> dict[str, Any]:
        sig = state["incident"]
        evidence = list(state.get("evidence") or [])
        affected_task = state.get("affected_task") or "transform"
        comparison = state.get("run_comparison") or {}
        failure_class = state.get("failure_class") or "generic_fallback"

        timeline = reconstruct_timeline(evidence, sig, affected_task)
        first_comp, blast_radius = identify_first_affected_component(
            dep_graph, affected_task, comparison, failure_class
        )

        deps.trace.log_event(
            stage="reconstruct_timeline",
            event_type="timeline_reconstructed",
            event_count=len(timeline),
            first_affected_component=first_comp,
            downstream_effects=blast_radius,
        )
        return {
            "timeline": timeline,
            "first_affected_component": first_comp,
            "downstream_effects": blast_radius,
        }

    async def diagnose_node(state: InvestigationState) -> dict[str, Any]:
        sig = state["incident"]
        result, pt, ct = await deps.model.synthesize_rca(
            signal=sig,
            failure_class=state.get("failure_class") or "generic_fallback",
            domain=state.get("domain") or "unknown",
            first_affected_component=state.get("first_affected_component") or state.get("affected_component") or "unknown",
            downstream_effects=state.get("downstream_effects") or [],
            hypotheses=state.get("hypotheses") or [],
            comparison=state.get("run_comparison") or {},
            evidence=state.get("evidence") or [],
            missing_evidence=state.get("missing_evidence") or [],
            timeline=state.get("timeline") or [],
            contradictions=state.get("contradictions") or [],
        )
        deps.trace.record_llm_usage("diagnose", pt, ct, "synthesize_rca")
        deps.trace.log_event(
            stage="diagnose",
            event_type="rca_drafted",
            root_cause=result.get("root_cause"),
            causal_chain_steps=len(result.get("causal_chain") or []),
        )
        return {
            "symptom": result.get("symptom", ""),
            "immediate_failure": result.get("immediate_failure", ""),
            "root_cause": result.get("root_cause", ""),
            "causal_chain": result.get("causal_chain") or [],
        }

    async def verify_node(state: InvestigationState) -> dict[str, Any]:
        sig = state["incident"]
        run_id = sig["run_id"]
        evidence = list(state.get("evidence") or [])
        missing = list(state.get("missing_evidence") or [])
        causal_chain = list(state.get("causal_chain") or [])
        hypotheses = list(state.get("hypotheses") or [])
        timeline = list(state.get("timeline") or [])
        contradictions = list(state.get("contradictions") or [])
        comparison = state.get("run_comparison") or {}
        playbook = state.get("playbook") or {}
        failure_class = state.get("failure_class") or "generic_fallback"
        round_num = int(state.get("round_number", 1))
        re_eval = int(state.get("re_evaluation_count", 0))
        attempted = set(state.get("attempted_tool_keys") or [])
        start_mono = float(state.get("start_time_monotonic") or time.monotonic())

        valid_ids = {ev.get("evidence_id") for ev in evidence if ev.get("evidence_id")}
        invalid_citations: list[str] = []
        unsupported_claims: list[str] = []

        for step in causal_chain:
            step_eids = list(step.get("evidence_ids") or [])
            if not step_eids:
                unsupported_claims.append(f"Causal step {step.get('step')}: '{step.get('description')}' has no evidence citation.")
            for eid in step_eids:
                if eid not in valid_ids:
                    invalid_citations.append(eid)

        causal_chain_valid = bool(causal_chain) and not invalid_citations and not unsupported_claims

        # Check commit-blame safety: never blame a specific commit when deployment metadata is missing!
        root_cause_text = state.get("root_cause") or ""
        dep_present = any(ev.get("source") == "deployment_metadata" and ev.get("run_id") == run_id for ev in evidence)
        blames_commit_without_proof = False
        if not dep_present:
            lower_rc = root_cause_text.lower()
            explicitly_abstained = any(
                phrase in lower_rc
                for phrase in (
                    "no specific commit can be blamed",
                    "cannot blame",
                    "deployment evidence is missing",
                    "deployment metadata is missing",
                )
            )
            if not explicitly_abstained and re.search(r"\b(commit|sha)\s+['\"]?[0-9a-f]{6,40}\b", lower_rc):
                blames_commit_without_proof = True

        # Compile clear human-readable missing evidence list.
        missing_descriptions: list[str] = []
        for m in missing:
            missing_descriptions.append(f"{m.get('tool')} (run={m.get('run_id')}): {m.get('reason')}")
        if not dep_present and not any("get_deployed_version" in s for s in missing_descriptions):
            missing_descriptions.append(
                f"get_deployed_version (run={run_id}): Deployment version metadata missing."
            )
        if failure_class == "gcp_service_degradation":
            missing_descriptions.append(
                "Authorized GCP cloud logs, audit events, and service-incident evidence are not available locally."
            )

        # Compute heuristic confidence breakdown with honest-uncertainty caps.
        breakdown = compute_confidence(
            playbook=playbook,
            evidence=evidence,
            missing_evidence=missing,
            hypotheses=hypotheses,
            causal_chain=causal_chain,
            timeline=timeline,
            contradictions=contradictions,
            comparison=comparison,
            failure_class=failure_class,
            causal_chain_valid=causal_chain_valid,
        )

        prev_conf = state.get("confidence")
        deps.trace.record_confidence("verify", prev_conf, breakdown.final_confidence, breakdown.model_dump())

        # Determine if untried follow-up tools remain (e.g., get_commit_diff or healthy baseline comparison).
        base_sha, deployed_sha = _extract_dep_shas(evidence, run_id)
        untried_commit_diff = bool(
            base_sha
            and deployed_sha
            and base_sha != deployed_sha
            and _tool_key("get_commit_diff", {"base_sha": base_sha, "deployed_sha": deployed_sha}) not in attempted
        )
        healthy_id = state.get("healthy_baseline_run_id")
        task = state.get("affected_task") or "transform"
        city = sig.get("city")
        untried_baseline = bool(
            healthy_id
            and healthy_id != run_id
            and (
                _tool_key("get_task_logs", {"run_id": healthy_id, "task": task}) not in attempted
                or _tool_key("get_raw_response", {"run_id": healthy_id, "city": city}) not in attempted
                or _tool_key("get_deployed_version", {"run_id": healthy_id}) not in attempted
            )
        )
        can_loop_tools = (
            (untried_commit_diff or untried_baseline)
            and round_num < deps.config.budget.max_rounds
            and deps.evidence_client.tool_call_count < deps.config.budget.max_tool_calls
            and (time.monotonic() - start_mono) < deps.config.budget.wall_clock_seconds
        )

        notes: list[str] = []
        if blames_commit_without_proof:
            notes.append("Blocked diagnosis: attempted to blame a commit without deployment proof.")
        if invalid_citations:
            notes.append(f"Invalid/unretrieved evidence citations found: {sorted(set(invalid_citations))}.")
        if unsupported_claims:
            notes.append(f"Found {len(unsupported_claims)} causal claim(s) missing evidence IDs.")
        if breakdown.cap_reasons:
            notes.extend(breakdown.cap_reasons)

        has_log = any(ev.get("source") == "prefect_logs" and ev.get("run_id") == run_id for ev in evidence)

        if can_loop_tools:
            recommended_action = "investigate_more"
            status = "investigating"
            needs_more = True
            needs_reeval = False
            notes.append("Untried high-value evidence (commit diff or healthy baseline) available; looping to plan_investigation.")
        elif (blames_commit_without_proof or invalid_citations or unsupported_claims) and re_eval < deps.config.budget.max_re_evaluations:
            recommended_action = "re_evaluate"
            status = "re_evaluating"
            needs_more = False
            needs_reeval = True
            notes.append("Citation or unsupported-claim issue detected; looping back to diagnose.")
        elif not has_log or breakdown.final_confidence < 0.45 or failure_class == "generic_fallback":
            recommended_action = "mark_inconclusive"
            status = "inconclusive"
            needs_more = False
            needs_reeval = False
        elif contradictions or not dep_present and failure_class in {"sql_transformation_error", "framework_app_code_defect", "infra_config_change"} or failure_class == "gcp_service_degradation":
            recommended_action = "finalize"
            status = "uncertain"
            needs_more = False
            needs_reeval = False
        else:
            recommended_action = "finalize"
            status = "confirmed"
            needs_more = False
            needs_reeval = False

        verification = {
            "passed": recommended_action == "finalize" and causal_chain_valid and not blames_commit_without_proof and not invalid_citations,
            "valid_evidence_ids": sorted(valid_ids),
            "invalid_citations": sorted(set(invalid_citations)),
            "unsupported_claims": unsupported_claims,
            "contradictions": contradictions,
            "missing_evidence": missing_descriptions,
            "causal_chain_valid": causal_chain_valid,
            "blames_commit_without_proof": blames_commit_without_proof,
            "needs_more_evidence": needs_more,
            "needs_re_evaluation": needs_reeval,
            "recommended_action": recommended_action,
            "notes": notes,
        }

        deps.trace.log_event(
            stage="verify",
            event_type="verification_completed",
            recommended_action=recommended_action,
            status=status,
            confidence=breakdown.final_confidence,
            causal_chain_valid=causal_chain_valid,
            contradiction_count=len(contradictions),
            missing_evidence_count=len(missing_descriptions),
        )

        # Increment loop counters when routing back.
        next_round = round_num + 1 if recommended_action == "investigate_more" else round_num
        next_reeval = re_eval + 1 if recommended_action == "re_evaluate" else re_eval
        if recommended_action == "investigate_more":
            deps.trace.record_loop("verify", next_round, "Untried follow-up evidence available", "plan_investigation")
        elif recommended_action == "re_evaluate":
            deps.trace.record_loop("verify", round_num, "Re-evaluating unsupported claim or citation issue", "diagnose")

        return {
            "verification": verification,
            "confidence": breakdown.final_confidence,
            "confidence_breakdown": breakdown.model_dump(),
            "status": status,
            "round_number": next_round,
            "re_evaluation_count": next_reeval,
        }

    async def generate_report_node(state: InvestigationState) -> dict[str, Any]:
        sig = state["incident"]
        incident_id = state["incident_id"]
        trace_ref = Path(state["trace_path"]).name
        evidence = list(state.get("evidence") or [])
        evidence_ids = [ev["evidence_id"] for ev in evidence if ev.get("evidence_id")]
        is_false_alarm = bool(state.get("is_false_alarm"))
        hypotheses = list(state.get("hypotheses") or [])
        supporting_hyps = [h for h in hypotheses if h.get("status") in {"supported", "inconclusive"}]
        rejected_hyps = [h for h in hypotheses if h.get("status") == "rejected"]
        downstream = list(state.get("downstream_effects") or [])
        contradictions = list(state.get("contradictions") or [])
        verification = state.get("verification") or {}
        missing_strings = list(verification.get("missing_evidence") or [])
        causal_chain_objs = list(state.get("causal_chain") or [])

        finding = None
        if is_false_alarm:
            status = "false_alarm"
            approval_status = "not_required_false_alarm"
            failure_class = "false_alarm"
            domain = "no_incident"
            root_cause = state.get("false_alarm_reason") or "Signal determined to be a false alarm."
            symptom = f"Signal '{sig.get('signal')}' raised for run '{sig.get('run_id')}'."
            immediate_failure = "No active failure confirmed in task execution evidence."
            first_comp = state.get("affected_component") or sig.get("task") or "unknown"
            confidence = 0.90 if evidence_ids else 0.70
            conf_breakdown = {
                "final_confidence": confidence,
                "disclaimer": "False alarm verified against task execution logs.",
            }
            if evidence_ids and not causal_chain_objs:
                causal_chain_objs = [
                    {
                        "step": 1,
                        "role": "symptom",
                        "component": first_comp,
                        "description": root_cause,
                        "evidence_ids": [evidence_ids[0]],
                    }
                ]
            impact = "None — healthy run confirmed; no downstream SLA breach."
        else:
            raw_status = state.get("status") or "inconclusive"
            status = raw_status if raw_status in {"confirmed", "uncertain", "inconclusive", "false_alarm"} else "inconclusive"
            approval_status = "pending_review"
            failure_class = state.get("failure_class") or "generic_fallback"
            domain = state.get("domain") or "unknown"
            root_cause = state.get("root_cause") or "Inconclusive: insufficient evidence."
            symptom = state.get("symptom") or f"Signal '{sig.get('signal')}' raised for run '{sig.get('run_id')}'."
            immediate_failure = state.get("immediate_failure") or symptom
            first_comp = state.get("first_affected_component") or state.get("affected_component") or "unknown"
            confidence = float(state.get("confidence") or 0.0)
            conf_breakdown = state.get("confidence_breakdown") or {}
            impact = (
                f"Downstream stages impacted: {', '.join(downstream)}."
                if downstream
                else f"Impact localized to '{first_comp}'."
            )

        if getattr(deps.evidence_client, "platform_tools", False) and not is_false_alarm:
            from agent.correlation import corroborate
            finding = corroborate(evidence, sig["run_id"])
            impact = "This run did not refresh its destination. Downstream impact has not been measured."
            if finding:
                failure_class, first_comp, root_cause, support = finding
                domain = {"load":"schema", "validate":"data_quality", "transform":"code_defect"}[first_comp]
                immediate_failure = root_cause
                causal_chain_objs = [dict(step=1, component=first_comp, role="root_cause",
                    description=root_cause, evidence_ids=[e["evidence_id"] for e in support])]
                refs = causal_chain_objs[0]["evidence_ids"]
                status = "confirmed" if (verification.get("passed") and not verification.get("unsupported_claims") and
                         not verification.get("contradictions") and
                         not verification.get("invalid_citations") and
                         set(refs).issubset(evidence_ids)) else "uncertain"
                supporting_hyps = [dict(id="observed", statement=root_cause, status="supported",
                                         supporting_evidence=refs)]
                rejected_hyps = [dict(id="upstream", statement="The upstream request failed.",
                    status="rejected", reasoning="The API returned HTTP 200 and a saved response.",
                    contradicting_evidence=[e["evidence_id"] for e in support if e["source"]=="raw_api_response"])]
                if first_comp == "validate":
                    rejected_hyps.append(dict(id="source", statement="The original API response lacked the field.",
                        status="rejected", reasoning="The field is present in the retrieved source and absent from the validation copy.",
                        contradicting_evidence=refs))
                deps.trace.log_event("verify","corroborated",{"claim":root_cause,"references":causal_chain_objs[0]["evidence_ids"]})
            elif status == "confirmed" and failure_class in ("schema_contract_change","data_quality_source_anomaly","framework_app_code_defect"):
                status = "uncertain"

        if getattr(deps.evidence_client, "platform_tools", False):
            application = getattr(deps.evidence_client, "environment", "live")
            if application == "lab":
                state["severity"] = "low"
                state["severity_justification"] = "Isolated lab database. No production tables are affected."
                impact = "One lab load stopped. Scheduled weather ingestion uses a separate database."
                downstream = []
            if not is_false_alarm and finding:
                state["classification_reasoning"] = root_cause
                if confidence > 0.95:
                    confidence = 0.95
                    conf_breakdown.update(final_confidence=confidence,cap_applied=confidence,
                        cap_reasons=["Heuristic coverage is not certainty."])
            if failure_class == "api_rate_limit_dependency" and not is_false_alarm:
                status = "uncertain"
                root_cause = "The upstream request failed. The provider-side cause has not been established."
        if sig.get("signal") == "stale_data" and getattr(deps.evidence_client, "platform_tools", False):
            raw = next((e for e in evidence if e["run_id"] == sig["run_id"]
                        and e["source"] == "raw_api_response" and e["payload"].get("freshness")), None)
            if raw:
                info = raw["payload"]["freshness"]
                age = info["source_age_seconds"] / 60
                limit = info["freshness_limit_seconds"] / 60
                failure_class, domain, first_comp = "data_quality_source_anomaly", "data_quality", "source"
                symptom = "The load completed with an outdated observation."
                immediate_failure = f"The reading was {age:.2f} minutes old at receipt, above the {limit:g}-minute limit."
                root_cause = immediate_failure + " The cause of the source delay is unknown."
                status = "uncertain"
                impact = "Consumers may see outdated data. Downstream impact has not been measured."
                if application == "lab":
                    impact = "The lab received an old reading. Scheduled ingestion uses a separate database."
                causal_chain_objs = [dict(step=1, component=first_comp, role="root_cause",
                    description=immediate_failure, evidence_ids=[raw["evidence_id"]])]
                state["classification_reasoning"] = root_cause
                missing_strings.append("Source publication history is needed to explain the delay.")
                rejected_hyps = []
                finding = None
        if sig.get("signal") == "volume_anomaly" and getattr(deps.evidence_client, "platform_tools", False):
            raw = next((e for e in evidence if e["run_id"] == sig["run_id"]
                        and e["source"] == "raw_api_response" and e["payload"].get("volume")), None)
            failure_class, domain, first_comp = "data_quality_source_anomaly", "data_quality", "ingestion"
            status, finding, rejected_hyps = "uncertain", None, []
            symptom = "The batch size differed from the expected volume."
            root_cause = immediate_failure = "Batch counts could not be verified."
            impact = "Batch totals may be unreliable. Downstream effects have not been measured."
            if application == "lab":
                impact = "Only the isolated Weather Lab batch is affected."
            if raw:
                v = raw["payload"]["volume"]
                immediate_failure = f"Volume {v['status']}. The batch accepted {v['actual']} observations, expected {v['expected']}."
                root_cause = immediate_failure + " The reason for the difference is unverified."
                causal_chain_objs = [dict(step=1, component=first_comp, role="root_cause",
                    description=immediate_failure, evidence_ids=[raw["evidence_id"]])]
            missing_strings.append("Check scheduling and delivery logs for the full batch.")
            state["classification_reasoning"] = root_cause
        if sig.get("signal") == "value_anomaly" and getattr(deps.evidence_client, "platform_tools", False):
            from monitoring.values import describe
            raw = next((e for e in evidence if e["run_id"] == sig["run_id"]
                        and e["source"] == "raw_api_response" and e["payload"].get("value_alerts")), None)
            failure_class, domain, first_comp = "data_quality_source_anomaly", "data_quality", "source"
            status, finding, rejected_hyps = "uncertain", None, []
            symptom = "The load succeeded with an unusual observation."
            root_cause = immediate_failure = "The reported anomaly could not be checked against source data."
            impact = ("Only the lab reading is affected. Scheduled ingestion uses a separate database."
                      if application == "lab" else "Summaries using this observation may be distorted.")
            causal_chain_objs = []
            if raw:
                values = raw["payload"]["body"]["current"]
                checks = raw["payload"]["value_alerts"]
                if all(values.get(f["field"]) == f["value"] for f in checks):
                    immediate_failure = " ".join(describe(f) for f in checks)
                    root_cause = immediate_failure + " The reason for the unusual reading is unverified."
                    causal_chain_objs = [dict(step=1, component=first_comp, role="root_cause",
                        description=immediate_failure, evidence_ids=[raw["evidence_id"]])]
            missing_strings.append("Compare the source reading and units with an independent observation.")
            state["classification_reasoning"] = root_cause
        if sig.get("signal") in ("duplicate_delivery", "slow_run", "silent_failure") and getattr(deps.evidence_client, "platform_tools", False):
            raw = next((e for e in evidence if e["run_id"] == sig["run_id"]
                        and e["source"] == "raw_api_response" and e["payload"].get("checks")), None)
            issues = raw["payload"]["checks"].get("issues", {}) if raw else {}
            first_comp = "ingestion"
            if sig["signal"] == "slow_run":
                failure_class, domain = "data_pipeline_failure", "pipeline"
            else:
                failure_class, domain = "data_quality_source_anomaly", "data_quality"
            status, finding, rejected_hyps = "uncertain", None, []
            symptom = "The load completed but triggered monitoring checks."
            immediate_failure = " ".join(issues.values()) or "The measurements are unavailable."
            root_cause = immediate_failure + " The underlying cause is unverified."
            impact = ("Only the isolated lab is affected." if application == "lab" else
                      "Consumers may receive late or unreliable data. Downstream effects are unverified.")
            causal_chain_objs = [dict(step=i, component=first_comp, role="root_cause",
                description=message, evidence_ids=[raw["evidence_id"]])
                for i, message in enumerate(issues.values(), 1)]
            missing_strings.append("Compare delivery logs, source records and task timings before assigning cause.")
            state["classification_reasoning"] = root_cause
        from agent.attribution import attribute
        attribution = attribute(evidence, sig["run_id"], finding, status == "confirmed", is_false_alarm)
        deps.trace.log_event("verify","git_attribution",attribution)
        usage_dict = deps.trace.finalize(
            status=status,
            round_number=int(state.get("round_number", 1)),
            re_evaluations=int(state.get("re_evaluation_count", 0)),
        )

        # Build both Team_Work_Split p.6 nested rca.causal_chain (with evidence IDs)
        # and Build Guide p.16 flat causal_chain summary strings.
        flat_chain = [
            f"{step.get('description', '')} [{', '.join(step.get('evidence_ids') or [])}]".strip()
            for step in causal_chain_objs
        ]

        package = RCAPackage(
            incident_id=incident_id,
            alert_id=sig.get("alert_id"),
            run_id=sig["run_id"],
            status=status,  # type: ignore[arg-type]
            approval_status=approval_status,  # type: ignore[arg-type]
            applied=False,
            severity=state.get("severity") or "medium",  # type: ignore[arg-type]
            severity_justification=state.get("severity_justification") or "",
            domain=domain,
            failure_class=failure_class,
            first_affected_component=first_comp,
            root_cause=root_cause,
            causal_chain=flat_chain,
            confidence=round(confidence, 2),
            evidence_ids=evidence_ids,
            impact=impact,
            rejected_hypotheses=[h.get("statement", "") for h in rejected_hyps],
            missing_evidence=missing_strings,
            trace_ref=trace_ref,
            signal=sig,
            grouped_alerts=state.get("grouped_alerts") or [],
            is_false_alarm=is_false_alarm,
            false_alarm_reason=state.get("false_alarm_reason"),
            symptom=symptom,
            affected_consumers=state.get("affected_consumers") or [],
            classification_reasoning=state.get("classification_reasoning") or "",
            playbook_used=state.get("playbook_name") or failure_class,
            rca=RCADetails(
                symptom=symptom,
                immediate_failure=immediate_failure,
                root_cause=root_cause,
                failure_class=failure_class,
                domain=domain,
                first_affected_component=first_comp,
                downstream_effects=downstream,
                causal_chain=causal_chain_objs,
                confidence=round(confidence, 2),
                confidence_breakdown=conf_breakdown,
                supporting_hypotheses=supporting_hyps,
                rejected_hypotheses=rejected_hyps,
                contradictions=contradictions,
                missing_evidence=missing_strings,
                verification=verification,
                run_comparison=state.get("run_comparison") or {},
            ),
            evidence=evidence,
            timeline=state.get("timeline") or [],
            contradictions=contradictions,
            security_flags=[f.model_dump() for f in deps.evidence_client.security_flags],
            read_only_enforced=True,
            usage=usage_dict,
        ).model_dump()

        package["git_attribution"] = attribution
        report_path_str: str | None = None
        if deps.config.save_report_json:
            deps.config.reports_dir.mkdir(parents=True, exist_ok=True)
            report_path = deps.config.reports_dir / f"{incident_id}_rca.json"
            report_path.write_text(json.dumps(package, indent=2, ensure_ascii=False), encoding="utf-8")
            report_path_str = str(report_path)

        if deps.memory is not None and deps.config.enable_sqlite_memory:
            deps.memory.save_incident_package(package)

        return {
            "status": status,
            "usage": usage_dict,
            "final_package": package,
            "report_path": report_path_str,
        }

    # Conditional routing functions
    def route_after_triage(state: InvestigationState) -> str:
        if state.get("is_false_alarm"):
            return "generate_report"
        return "classify"

    def route_after_verify(state: InvestigationState) -> str:
        action = (state.get("verification") or {}).get("recommended_action", "finalize")
        if action == "investigate_more":
            return "plan_investigation"
        if action == "re_evaluate":
            return "diagnose"
        return "generate_report"

    # Assemble genuine LangGraph StateGraph.
    workflow = StateGraph(InvestigationState)
    workflow.add_node("triage", triage_node)
    workflow.add_node("classify", classify_node)
    workflow.add_node("select_playbook", select_playbook_node)
    workflow.add_node("generate_hypotheses", generate_hypotheses_node)
    workflow.add_node("plan_investigation", plan_investigation_node)
    workflow.add_node("collect_evidence", collect_evidence_node)
    workflow.add_node("test_hypotheses", test_hypotheses_node)
    workflow.add_node("reconstruct_timeline", reconstruct_timeline_node)
    workflow.add_node("diagnose", diagnose_node)
    workflow.add_node("verify", verify_node)
    workflow.add_node("generate_report", generate_report_node)

    workflow.add_edge(START, "triage")
    workflow.add_conditional_edges(
        "triage",
        route_after_triage,
        {"generate_report": "generate_report", "classify": "classify"},
    )
    workflow.add_edge("classify", "select_playbook")
    workflow.add_edge("select_playbook", "generate_hypotheses")
    workflow.add_edge("generate_hypotheses", "plan_investigation")
    workflow.add_edge("plan_investigation", "collect_evidence")
    workflow.add_edge("collect_evidence", "test_hypotheses")
    workflow.add_edge("test_hypotheses", "reconstruct_timeline")
    workflow.add_edge("reconstruct_timeline", "diagnose")
    workflow.add_edge("diagnose", "verify")
    workflow.add_conditional_edges(
        "verify",
        route_after_verify,
        {
            "plan_investigation": "plan_investigation",
            "diagnose": "diagnose",
            "generate_report": "generate_report",
        },
    )
    workflow.add_edge("generate_report", END)

    return workflow
