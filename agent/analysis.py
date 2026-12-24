"""Generic, domain-agnostic analysis helpers for triage, comparison, timeline,
contradiction detection, and confidence scoring (NO hardcoded incident answers).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

import networkx as nx

from agent.state import ConfidenceBreakdown, EvidenceRecord, TimelineEvent


def parse_utc(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        cleaned = ts.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def build_dependency_graph(edges: tuple[tuple[str, str], ...]) -> nx.DiGraph:
    """Build directed pipeline dependency graph using NetworkX (Build Guide p.6 & p.17)."""
    g = nx.DiGraph()
    for src, dst in edges:
        g.add_edge(src, dst)
    return g


def downstream_consumers(graph: nx.DiGraph, component: str) -> list[str]:
    if component not in graph:
        return []
    return sorted(nx.descendants(graph, component))


def normalize_component(task: str | None, signal_name: str | None = None) -> str:
    """Map task/signal label to a canonical pipeline stage node without hardcoding incident names."""
    t = (task or "").lower()
    s = (signal_name or "").lower()
    if any(k in t for k in ("fetch", "extract", "ingest", "api")):
        return "fetch"
    if any(k in t for k in ("raw", "bronze", "landing")):
        return "raw_store"
    if any(k in t for k in ("validat", "quality", "check", "schema")):
        return "validate"
    if any(k in t for k in ("transform", "parse", "sql", "clean", "normali")):
        return "transform"
    if any(k in t for k in ("load", "upsert", "write", "sink", "db")):
        return "load"
    if any(k in t for k in ("aggregat", "summary", "hourly", "daily", "report")):
        return "aggregates"
    if "stale" in s or "freshness" in s:
        return "load"
    if "fetch" in s or "api" in s or "rate_limit" in s:
        return "fetch"
    return task or "transform"


def group_related_alerts(primary_signal: dict[str, Any]) -> list[dict[str, Any]]:
    """Group primary alert with any related alerts sharing run, task, city, or time proximity."""
    grouped: list[dict[str, Any]] = [
        {
            "alert_id": primary_signal.get("alert_id") or primary_signal.get("incident_id"),
            "run_id": primary_signal.get("run_id"),
            "task": primary_signal.get("task"),
            "city": primary_signal.get("city"),
            "signal": primary_signal.get("signal"),
            "timestamp": primary_signal.get("timestamp"),
            "relationship": "primary",
        }
    ]
    primary_ts = parse_utc(primary_signal.get("timestamp"))
    primary_run = primary_signal.get("run_id")
    primary_task = primary_signal.get("task")
    primary_city = primary_signal.get("city")

    for rel in primary_signal.get("related_alerts") or []:
        if not isinstance(rel, dict):
            continue
        rel_ts = parse_utc(rel.get("timestamp"))
        same_run = rel.get("run_id") == primary_run
        same_task = bool(primary_task and rel.get("task") == primary_task)
        same_city = bool(primary_city and rel.get("city") == primary_city)
        close_time = bool(primary_ts and rel_ts and abs((rel_ts - primary_ts).total_seconds()) <= 1800)
        if same_run or (close_time and (same_task or same_city)):
            entry = dict(rel)
            entry["relationship"] = "grouped_same_run" if same_run else "grouped_time_window"
            grouped.append(entry)
    return grouped


def assess_severity(
    signal_name: str,
    affected_component: str,
    consumers: list[str],
    consumer_criticality: dict[str, str],
    freshness_lag_minutes: float | None,
    freshness_sla_minutes: int,
    is_false_alarm: bool,
) -> tuple[str, str, bool]:
    """Justify severity objectively using freshness SLA target and downstream consumers."""
    if is_false_alarm:
        return "low", "Signal classified as false alarm or healthy baseline; no SLA breach or consumer impact.", False

    tier_1 = [c for c in consumers if consumer_criticality.get(c) == "tier_1_analytics"]
    breached = freshness_lag_minutes is not None and freshness_lag_minutes > freshness_sla_minutes
    s_low = (signal_name or "").lower()

    if tier_1 and breached and freshness_lag_minutes is not None and freshness_lag_minutes >= freshness_sla_minutes * 2:
        return (
            "critical",
            (
                f"Freshness lag ({freshness_lag_minutes:.1f} min) exceeds 2x SLA target ({freshness_sla_minutes} min) "
                f"and impacts tier-1 consumers ({', '.join(tier_1)})."
            ),
            True,
        )
    if tier_1 and (breached or any(k in s_low for k in ("fail", "outage", "stale", "error", "schema"))):
        lag_msg = (
            f"freshness lag {freshness_lag_minutes:.1f}m > SLA {freshness_sla_minutes}m"
            if breached and freshness_lag_minutes is not None
            else f"freshness SLA target {freshness_sla_minutes}m at risk"
        )
        return (
            "high",
            f"Component '{affected_component}' blocks downstream consumers ({', '.join(consumers)}); {lag_msg}.",
            breached,
        )
    if consumers or breached:
        return (
            "medium",
            (
                f"Component '{affected_component}' impacts {len(consumers)} downstream stage(s); "
                f"freshness SLA target is {freshness_sla_minutes} min."
            ),
            breached,
        )
    return "low", f"Localized signal on '{affected_component}' with no tier-1 downstream consumers identified.", breached


def evidence_to_text(evidence: list[dict[str, Any]], run_id: str | None = None) -> str:
    """Flatten retrieved evidence payloads into searchable text for playbook/signal matching."""
    chunks: list[str] = []
    for ev in evidence:
        if run_id and ev.get("run_id") != run_id and ev.get("source") != "git_diff":
            continue
        payload = ev.get("payload", {})
        chunks.append(json.dumps(payload, ensure_ascii=False))
    return "\n".join(chunks)


def _extract_payload_keys(raw_payload: dict[str, Any]) -> list[str]:
    """Extract leaf and section keys from a raw API payload without assuming fixed field names."""
    body = raw_payload.get("body") if isinstance(raw_payload.get("body"), dict) else raw_payload
    if not isinstance(body, dict):
        return []
    ignored_meta = {
        "http_status",
        "latency_ms",
        "fetched_at",
        "city",
        "url",
        "status_code",
        "latitude",
        "longitude",
        "elevation",
        "timezone",
        "timezone_abbreviation",
        "utc_offset_seconds",
        "generationtime_ms",
    }
    keys: list[str] = []
    for k, v in body.items():
        if k in ignored_meta:
            continue
        if isinstance(v, dict):
            keys.extend(str(sub_k) for sub_k in v.keys())
        else:
            keys.append(str(k))
    return sorted(set(keys))


def _extract_http_status(raw_payload: dict[str, Any] | None) -> int | None:
    if not raw_payload:
        return None
    for key in ("http_status", "status_code", "status"):
        val = raw_payload.get(key)
        if isinstance(val, int):
            return val
        if isinstance(val, str) and val.isdigit():
            return int(val)
    return None


def _extract_log_text(ev: dict[str, Any] | None) -> str:
    if not ev:
        return ""
    payload = ev.get("payload", {})
    parts = [
        str(payload.get("log_text", "")),
        str(payload.get("error", "")),
        str(payload.get("exception", "")),
        str(payload.get("message", "")),
    ]
    return "\n".join(p for p in parts if p).strip()


def extract_error_features(log_text: str) -> dict[str, Any]:
    """Extract generic technical error signatures from log text (no hardcoded answers)."""
    features: dict[str, Any] = {
        "has_error": False,
        "python_exception": None,
        "missing_key": None,
        "sql_error": False,
        "sql_detail": None,
        "schema_error": False,
        "permission_error": False,
        "connection_refused": False,
        "api_rate_limit": False,
        "api_timeout_or_5xx": False,
        "validation_error": False,
        "gcp_error": False,
        "pipeline_worker_error": False,
    }
    if not log_text:
        return features

    low = log_text.lower()
    if any(tok in low for tok in ("error", "exception", "traceback", "failed", "timeout", "denied", "refused", "429")):
        features["has_error"] = True

    py_exc = re.search(
        r"\b(KeyError|AttributeError|TypeError|ValueError|IndexError|NameError|ImportError|ModuleNotFoundError)\b\s*:?\s*([^\n]{0,120})",
        log_text,
    )
    if py_exc:
        features["python_exception"] = py_exc.group(1)
        detail = py_exc.group(2).strip()
        key_m = re.search(r"['\"]([A-Za-z0-9_.\-]+)['\"]", detail)
        if key_m:
            features["missing_key"] = key_m.group(1)

    if any(
        tok in low
        for tok in (
            "syntax error",
            "programmingerror",
            "division by zero",
            "invalid input syntax",
            "sqlstate",
            "group by",
            "operator does not exist",
            "cast failed",
            "invalid sql",
            "query failed",
        )
    ):
        features["sql_error"] = True
        sql_line = re.search(r"(syntax error[^\n]*|programmingerror[^\n]*|division by zero[^\n]*|invalid input syntax[^\n]*|sqlstate[^\n]*)", log_text, re.IGNORECASE)
        features["sql_detail"] = sql_line.group(1).strip() if sql_line else "SQL execution error detected in logs."

    if any(
        tok in low
        for tok in (
            "undefined column",
            "undefinedcolumn",
            "column does not exist",
            "unknown column",
            "no such column",
            "nosuchcolumn",
            "schema mismatch",
            "schema drift",
            "relation does not exist",
        )
    ) or bool(re.search(r"(column|relation|table)\s+['\"\w.]+\s+does not exist", low)):
        features["schema_error"] = True

    if any(tok in low for tok in ("permission denied", "insufficient privilege", "access denied", "unauthorized", "401", "403", "authentication failed")):
        features["permission_error"] = True

    if any(tok in low for tok in ("connection refused", "could not connect to server", "econnrefused", "oomkilled", "disk full")):
        features["connection_refused"] = True

    if "429" in low or "too many requests" in low or "rate limit" in low:
        features["api_rate_limit"] = True

    if any(tok in low for tok in ("read timeout", "connect timeout", "502", "503", "504", "bad gateway", "max retries exceeded", "api timeout")):
        features["api_timeout_or_5xx"] = True

    if any(tok in low for tok in ("validationerror", "validation failed", "field required", "out of range", "quarantine", "null value", "invalid humidity", "invalid value")):
        features["validation_error"] = True

    if any(tok in low for tok in ("bigquery", "gcs", "google cloud", "gcp", "cloud run", "quota exceeded", "resource exhausted", "iam policy")):
        features["gcp_error"] = True

    if any(tok in low for tok in ("worker stopped", "executor lost", "heartbeat", "missed schedule", "stalled")):
        features["pipeline_worker_error"] = True

    return features


def compare_failed_vs_healthy(
    evidence: list[dict[str, Any]],
    failed_run_id: str,
    healthy_run_id: str | None,
) -> dict[str, Any]:
    """Compare failed run artifacts against healthy baseline run artifacts."""
    def _latest(run_id: str, source: str) -> dict[str, Any] | None:
        matches = [ev for ev in evidence if ev.get("run_id") == run_id and ev.get("source") == source]
        return matches[-1] if matches else None

    failed_log = _latest(failed_run_id, "prefect_logs")
    failed_raw = _latest(failed_run_id, "raw_api_response")
    failed_dep = _latest(failed_run_id, "deployment_metadata")
    diffs = [ev for ev in evidence if ev.get("source") == "git_diff"]
    diff_ev = diffs[-1] if diffs else None

    failed_features = extract_error_features(_extract_log_text(failed_log))
    failed_http = _extract_http_status(failed_raw.get("payload") if failed_raw else None)
    failed_keys = _extract_payload_keys(failed_raw.get("payload", {})) if failed_raw else []
    failed_sha = (failed_dep.get("payload") or {}).get("deployed_sha") if failed_dep else None

    comparison: dict[str, Any] = {
        "failed_run_id": failed_run_id,
        "healthy_run_id": healthy_run_id,
        "baseline_available": False,
        "failed_http_status": failed_http,
        "healthy_http_status": None,
        "failed_payload_keys": failed_keys,
        "healthy_payload_keys": [],
        "keys_removed_from_source": [],
        "keys_added_in_source": [],
        "failed_deployed_sha": failed_sha,
        "healthy_deployed_sha": None,
        "deployed_sha_changed": None,
        "failed_error_features": failed_features,
        "diff_summary": None,
        "diff_lines": None,
        "diff_modifies_missing_key": False,
        "diff_modifies_sql": False,
        "failed_log_evidence_id": failed_log.get("evidence_id") if failed_log else None,
        "failed_raw_evidence_id": failed_raw.get("evidence_id") if failed_raw else None,
        "failed_dep_evidence_id": failed_dep.get("evidence_id") if failed_dep else None,
        "diff_evidence_id": diff_ev.get("evidence_id") if diff_ev else None,
        "healthy_log_evidence_id": None,
        "healthy_raw_evidence_id": None,
        "healthy_dep_evidence_id": None,
    }

    if diff_ev:
        dp = diff_ev.get("payload") or {}
        diff_text = str(dp.get("diff") or "")
        comparison["diff_summary"] = dp.get("summary") or dp.get("commit_message")
        comparison["diff_lines"] = diff_text
        mk = failed_features.get("missing_key")
        if mk and re.search(rf"\b{re.escape(mk)}\b", diff_text):
            comparison["diff_modifies_missing_key"] = True
        if re.search(r"\b(SELECT|INSERT|UPDATE|DELETE|FROM|WHERE|GROUP BY|JOIN|CAST)\b", diff_text, re.IGNORECASE):
            comparison["diff_modifies_sql"] = True

    if healthy_run_id:
        h_log = _latest(healthy_run_id, "prefect_logs")
        h_raw = _latest(healthy_run_id, "raw_api_response")
        h_dep = _latest(healthy_run_id, "deployment_metadata")
        if h_log or h_raw or h_dep:
            comparison["baseline_available"] = True
        h_http = _extract_http_status(h_raw.get("payload") if h_raw else None)
        h_keys = _extract_payload_keys(h_raw.get("payload", {})) if h_raw else []
        h_sha = (h_dep.get("payload") or {}).get("deployed_sha") if h_dep else None

        comparison["healthy_http_status"] = h_http
        comparison["healthy_payload_keys"] = h_keys
        comparison["healthy_deployed_sha"] = h_sha
        comparison["healthy_log_evidence_id"] = h_log.get("evidence_id") if h_log else None
        comparison["healthy_raw_evidence_id"] = h_raw.get("evidence_id") if h_raw else None
        comparison["healthy_dep_evidence_id"] = h_dep.get("evidence_id") if h_dep else None

        if failed_keys and h_keys:
            comparison["keys_removed_from_source"] = sorted(set(h_keys) - set(failed_keys))
            comparison["keys_added_in_source"] = sorted(set(failed_keys) - set(h_keys))
        if failed_sha and h_sha:
            comparison["deployed_sha_changed"] = failed_sha != h_sha

    return comparison


def reconstruct_timeline(
    evidence: list[dict[str, Any]],
    signal: dict[str, Any],
    affected_task: str,
) -> list[dict[str, Any]]:
    """Build a chronological UTC timeline from all retrieved evidence and alert signal."""
    events: list[TimelineEvent] = []

    for ev in evidence:
        src = ev.get("source", "")
        rid = ev.get("run_id", "")
        ts = ev.get("observed_at", "")
        eid = ev.get("evidence_id")
        payload = ev.get("payload") or {}

        if src == "prefect_logs":
            status = str(payload.get("status") or "unknown")
            feats = extract_error_features(_extract_log_text(ev))
            summary = (
                f"Run {rid} task '{payload.get('task') or affected_task}' status={status}"
                + (f" ({feats['python_exception']})" if feats["python_exception"] else "")
                + (" (SQL error)" if feats["sql_error"] else "")
                + (" (permission denied)" if feats["permission_error"] else "")
                + (" (rate limit 429)" if feats["api_rate_limit"] else "")
            )
            events.append(
                TimelineEvent(
                    timestamp=ts,
                    component=normalize_component(payload.get("task") or affected_task),
                    event_type="task_execution",
                    summary=summary,
                    evidence_id=eid,
                    run_id=rid,
                    status=status,
                )
            )
        elif src == "raw_api_response":
            http = _extract_http_status(payload)
            events.append(
                TimelineEvent(
                    timestamp=ts,
                    component="fetch",
                    event_type="api_response",
                    summary=f"Run {rid} upstream API response HTTP {http if http is not None else 'unknown'} (keys={len(_extract_payload_keys(payload))})",
                    evidence_id=eid,
                    run_id=rid,
                    status="ok" if http == 200 else str(http or "unknown"),
                )
            )
        elif src == "deployment_metadata":
            events.append(
                TimelineEvent(
                    timestamp=ts,
                    component="deployment",
                    event_type="deployed_version",
                    summary=f"Run {rid} executed with deployed SHA {payload.get('deployed_sha')} (base={payload.get('base_sha')})",
                    evidence_id=eid,
                    run_id=rid,
                    status="recorded",
                )
            )
        elif src == "git_diff":
            events.append(
                TimelineEvent(
                    timestamp=ts,
                    component="repository",
                    event_type="commit_diff",
                    summary=f"Commit diff {payload.get('base_sha')}..{payload.get('deployed_sha')}: {payload.get('summary') or 'code change'}",
                    evidence_id=eid,
                    run_id=rid,
                    status="changed",
                )
            )

    if signal.get("timestamp"):
        events.append(
            TimelineEvent(
                timestamp=str(signal["timestamp"]),
                component=normalize_component(affected_task, signal.get("signal")),
                event_type="alert_fired",
                summary=f"Abnormal signal '{signal.get('signal')}' raised for run {signal.get('run_id')}",
                evidence_id=None,
                run_id=signal.get("run_id"),
                status="alert",
            )
        )

    def _sort_key(item: TimelineEvent) -> tuple[int, str]:
        dt = parse_utc(item.timestamp)
        if dt is None:
            return (1, item.timestamp)
        return (0, dt.isoformat())

    events.sort(key=_sort_key)
    return [e.model_dump() for e in events]


def detect_contradictions(
    evidence: list[dict[str, Any]],
    signal: dict[str, Any],
    comparison: dict[str, Any],
    failure_class: str,
) -> list[str]:
    """Identify factual conflicts between retrieved evidence sources."""
    contradictions: list[str] = []
    failed_run_id = signal.get("run_id")
    signal_name = str(signal.get("signal") or "").lower()
    failed_http = comparison.get("failed_http_status")
    feats = comparison.get("failed_error_features") or {}

    # 1. Upstream API outage claimed vs HTTP 200 OK recorded.
    if failure_class == "api_rate_limit_dependency" and failed_http == 200 and not feats.get("api_rate_limit") and not feats.get("api_timeout_or_5xx"):
        contradictions.append(
            f"Signal/classification points to upstream API failure, but recorded raw response for run {failed_run_id} returned HTTP 200 OK."
        )

    # 2. Failed task logs explicitly say success while alert says failure.
    for ev in evidence:
        if ev.get("run_id") == failed_run_id and ev.get("source") == "prefect_logs":
            payload = ev.get("payload") or {}
            log_status = str(payload.get("status") or "").lower()
            if "fail" in signal_name and log_status == "success" and not feats.get("has_error"):
                contradictions.append(
                    f"Alert '{signal.get('signal')}' reports failure for run {failed_run_id}, but task log ({ev.get('evidence_id')}) reports status='success' with no errors."
                )
            # Explicit contradiction flag inside raw source/log mismatch (e.g., payload says valid vs log says missing).
            if payload.get("reported_http_status") and failed_http and int(payload["reported_http_status"]) != int(failed_http):
                contradictions.append(
                    f"Task log ({ev.get('evidence_id')}) reports HTTP {payload['reported_http_status']} while raw response ({comparison.get('failed_raw_evidence_id')}) recorded HTTP {failed_http}."
                )

    # 3. Raw API response failed (429/5xx) while internal logs claim valid input transformation bug.
    if failed_http in {429, 500, 502, 503, 504} and feats.get("sql_error"):
        contradictions.append(
            f"Raw API returned HTTP {failed_http} ({comparison.get('failed_raw_evidence_id')}), yet task log ({comparison.get('failed_log_evidence_id')}) also reports a SQL error; investigate whether stale/fallback input was executed."
        )

    # 4. Data-quality / missing-field claim vs raw payload actually containing the baseline key.
    missing_key = feats.get("missing_key")
    if missing_key and missing_key in (comparison.get("failed_payload_keys") or []) and feats.get("python_exception") == "KeyError":
        contradictions.append(
            f"Task log reports KeyError for '{missing_key}', yet raw API response ({comparison.get('failed_raw_evidence_id')}) appears to include key '{missing_key}'."
        )

    # 5. Deployed SHA mismatch with git diff target SHA.
    failed_sha = comparison.get("failed_deployed_sha")
    for ev in evidence:
        if ev.get("source") == "git_diff":
            diff_dep = (ev.get("payload") or {}).get("deployed_sha")
            if failed_sha and diff_dep and failed_sha != diff_dep:
                contradictions.append(
                    f"Commit diff ({ev.get('evidence_id')}) targets SHA '{diff_dep}', which does not match deployed SHA '{failed_sha}' for run {failed_run_id}."
                )

    # 6. Conflicting log statuses across multiple log records for the same failed run.
    statuses = {
        str((ev.get("payload") or {}).get("status")).lower()
        for ev in evidence
        if ev.get("run_id") == failed_run_id
        and ev.get("source") == "prefect_logs"
        and (ev.get("payload") or {}).get("status")
    }
    if "success" in statuses and "failed" in statuses:
        contradictions.append(
            f"Conflicting execution statuses ({sorted(statuses)}) recorded across task log records for run {failed_run_id}."
        )

    return contradictions


def identify_first_affected_component(
    graph: nx.DiGraph,
    affected_task: str,
    comparison: dict[str, Any],
    failure_class: str,
) -> tuple[str, list[str]]:
    """Trace dependency graph to pinpoint the earliest failing component and downstream blast radius."""
    failed_http = comparison.get("failed_http_status")
    feats = comparison.get("failed_error_features") or {}
    keys_removed = comparison.get("keys_removed_from_source") or []
    missing_key = feats.get("missing_key")

    if failure_class == "api_rate_limit_dependency" or (failed_http is not None and failed_http >= 400):
        first = "upstream_api"
    elif feats.get("validation_error") or (missing_key and missing_key in keys_removed):
        first = "validate"
    elif feats.get("sql_error") or feats.get("python_exception") == "KeyError":
        first = normalize_component(affected_task)
    elif feats.get("permission_error") or feats.get("connection_refused") or feats.get("schema_error"):
        first = "load"
    else:
        first = normalize_component(affected_task)

    blast_radius = downstream_consumers(graph, first)
    return first, blast_radius


def compute_confidence(
    playbook: dict[str, Any],
    evidence: list[dict[str, Any]],
    missing_evidence: list[dict[str, Any]],
    hypotheses: list[dict[str, Any]],
    causal_chain: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
    contradictions: list[str],
    comparison: dict[str, Any],
    failure_class: str,
    causal_chain_valid: bool,
) -> ConfidenceBreakdown:
    """Compute heuristic confidence score per Build Guide p.14.

    Weights:
    - Required evidence: 30%
    - Direct causal evidence: 25%
    - Timeline/dependencies: 20%
    - Independent agreement: 15%
    - Rejected alternatives: 10%
    """
    required_tools = list(playbook.get("required_evidence") or ["get_task_logs"])
    sources_present = {ev.get("source") for ev in evidence}
    missing_tools = {m.get("tool") for m in missing_evidence}

    tool_to_source = {
        "get_task_logs": "prefect_logs",
        "get_raw_response": "raw_api_response",
        "get_deployed_version": "deployment_metadata",
        "get_commit_diff": "git_diff",
    }

    # 1. Required evidence (0.30)
    req_met = sum(1 for t in required_tools if tool_to_source.get(t, t) in sources_present)
    req_score = 0.30 * (req_met / max(1, len(required_tools)))

    # 2. Direct causal evidence (0.25)
    cited_ids = {eid for step in causal_chain for eid in (step.get("evidence_ids") or [])}
    valid_ids = {ev.get("evidence_id") for ev in evidence if ev.get("evidence_id")}
    direct_ok = bool(cited_ids and cited_ids.issubset(valid_ids) and causal_chain_valid)
    has_log = "prefect_logs" in sources_present
    has_diff = "git_diff" in sources_present
    if direct_ok and has_log and (has_diff or failure_class in {"api_rate_limit_dependency", "data_quality_source_anomaly", "infra_config_change", "auth_permissions_connectivity", "schema_contract_change"}):
        direct_score = 0.25
    elif direct_ok and has_log:
        direct_score = 0.16
    elif has_log:
        direct_score = 0.08
    else:
        direct_score = 0.0

    # 3. Timeline & dependencies (0.20)
    has_multi_events = len(timeline) >= 3
    has_baseline = bool(comparison.get("baseline_available"))
    timeline_score = (0.12 if has_multi_events else 0.05 if timeline else 0.0) + (0.08 if has_baseline else 0.0)

    # 4. Independent agreement (0.15)
    distinct_sources = len(sources_present)
    if distinct_sources >= 3 and not contradictions:
        agree_score = 0.15
    elif distinct_sources >= 2 and not contradictions:
        agree_score = 0.10
    elif distinct_sources >= 2:
        agree_score = 0.04
    else:
        agree_score = 0.02

    # 5. Rejected alternatives (0.10)
    rejected = [h for h in hypotheses if h.get("status") == "rejected"]
    rejected_score = min(0.10, 0.05 * len(rejected))

    raw_total = round(req_score + direct_score + timeline_score + agree_score + rejected_score, 4)

    # Apply honest-uncertainty caps when direct evidence is missing or contradictions remain.
    cap: float | None = None
    cap_reasons: list[str] = []

    def _apply_cap(limit: float, reason: str) -> None:
        nonlocal cap
        cap_reasons.append(reason)
        if cap is None or limit < cap:
            cap = limit

    if not has_log:
        _apply_cap(0.35, "Core task log evidence is missing.")

    if "get_deployed_version" in missing_tools or "deployment_metadata" not in sources_present:
        if failure_class in {"sql_transformation_error", "framework_app_code_defect", "infra_config_change", "generic_fallback"}:
            _apply_cap(0.62, "Deployment version evidence is missing; cannot attribute failure to a specific commit.")

    if "get_commit_diff" in missing_tools and failure_class in {"sql_transformation_error", "framework_app_code_defect"}:
        _apply_cap(0.68, "Commit diff evidence is missing; cannot verify exact changed code lines.")

    if "get_raw_response" in missing_tools and failure_class in {"framework_app_code_defect", "data_quality_source_anomaly", "api_rate_limit_dependency"}:
        _apply_cap(0.60, "Raw upstream API response is missing; cannot fully rule out upstream payload issues.")

    if contradictions:
        _apply_cap(0.55, f"Unresolved contradiction(s) detected across evidence sources ({len(contradictions)}).")

    if failure_class == "gcp_service_degradation":
        _apply_cap(0.60, "Authorized GCP cloud logs/audit events are unavailable locally.")

    if failure_class == "generic_fallback":
        _apply_cap(0.65, "Unseen/ambiguous failure class investigated with generic fallback playbook.")

    final_conf = round(min(raw_total, cap) if cap is not None else raw_total, 2)
    return ConfidenceBreakdown(
        required_evidence_score=round(req_score, 4),
        direct_causal_evidence_score=round(direct_score, 4),
        timeline_dependency_score=round(timeline_score, 4),
        independent_agreement_score=round(agree_score, 4),
        rejected_alternatives_score=round(rejected_score, 4),
        raw_total=round(raw_total, 4),
        cap_applied=cap,
        cap_reasons=cap_reasons,
        final_confidence=final_conf,
    )
