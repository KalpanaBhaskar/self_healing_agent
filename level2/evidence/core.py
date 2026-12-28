"""Person 2 entry point: level2.evidence.analyze(ctx) -> impact.

Read-only evidence impact analysis. Consumes the Person 1 context object and
returns the contracted impact object:

    {"timeline": [...], "upstream": [...], "downstream": [...],
     "affected": [{"component", "status", "evidence_ids"}],
     "missing": [...], "evidence_ids": [...]}

Every claim is either cited (status "observed" requires evidence_ids) or
labelled uncertain (status "possible"). Untrusted text is sanitized; secrets
are masked; injection attempts are flagged in the timeline, never followed.
"""

from __future__ import annotations

from typing import Any

from . import graph as gp
from . import normalize as nz

MAX_TIMELINE = 80
MAX_FLAGS = 20


def _as_ctx(obj: Any) -> dict[str, Any]:
    """Accept a ctx object or a full package containing one."""
    if isinstance(obj, dict) and isinstance(obj.get("ctx"), dict) and "report" not in obj:
        return obj["ctx"]
    return obj if isinstance(obj, dict) else {}


def _records(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize report.evidence entries to {id, source, observed_at, locator, payload}."""
    raw = report.get("evidence")
    if not isinstance(raw, list):
        return []
    records = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        eid = item.get("evidence_id") or item.get("id")
        if not isinstance(eid, str) or not eid.strip():
            continue
        payload = item.get("payload")
        records.append({
            "id": eid.strip(),
            "source": str(item.get("source") or "unknown"),
            "observed_at": nz.norm_ts(item.get("observed_at") or item.get("timestamp")),
            "locator": str(item.get("locator") or ""),
            "payload": payload if payload is None or isinstance(payload, (dict, list, str, int, float, bool)) else str(payload),
        })
    return records


def _causal_steps(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect causal-chain steps across the known report shapes."""
    steps: list[dict[str, Any]] = []
    rca = report.get("rca") if isinstance(report.get("rca"), dict) else {}
    candidates = [rca.get("causal_chain"), report.get("causal_chain")]
    for chain in candidates:
        if not isinstance(chain, list):
            continue
        for item in chain:
            if isinstance(item, str):
                steps.append({"description": item, "component": None, "ids": []})
            elif isinstance(item, dict):
                ids: list[str] = []
                for key in ("evidence_ids", "evidence", "citations"):
                    for ref in item.get(key) or []:
                        if isinstance(ref, str):
                            ids.append(ref)
                        elif isinstance(ref, dict):
                            rid = ref.get("evidence_id") or ref.get("id")
                            if isinstance(rid, str):
                                ids.append(rid)
                desc = (item.get("description") or item.get("claim") or item.get("summary")
                        or item.get("text") or item.get("role") or "")
                comp = item.get("component")
                steps.append({
                    "description": str(desc),
                    "component": nz.canonical_component(comp) if comp else None,
                    "ids": ids,
                })
    return steps


def _missing_entries(report: dict[str, Any], rca: dict[str, Any]) -> list[str]:
    out: list[str] = []
    verification = rca.get("verification") if isinstance(rca.get("verification"), dict) else {}
    for value in (report.get("missing_evidence"), rca.get("missing_evidence"),
                  verification.get("missing_evidence")):
        out.extend(nz.as_list_of_strings(value))
    # De-duplicate, preserving order.
    seen, deduped = set(), []
    for item in out:
        if item not in seen:
            seen.add(item)
            deduped.append(item)
    return deduped


def _has_baseline(report: dict[str, Any], records: list[dict[str, Any]], rca: dict[str, Any]) -> bool:
    if report.get("healthy_baseline_run_id") or report.get("baseline_run_id"):
        return True
    comparison = rca.get("run_comparison") or report.get("run_comparison")
    if isinstance(comparison, dict) and comparison:
        return True
    for record in records:
        haystack = " ".join(nz.iter_strings(record["payload"])) + " " + record["source"] + " " + record["locator"]
        if "baseline" in haystack.lower() or "healthy" in haystack.lower():
            return True
    return False


def _focus_component(report: dict[str, Any], ctx: dict[str, Any], steps: list[dict[str, Any]]) -> str:
    rca = report.get("rca") if isinstance(report.get("rca"), dict) else {}
    incident = report.get("incident") if isinstance(report.get("incident"), dict) else {}
    signal = ctx.get("signal") if isinstance(ctx.get("signal"), dict) else report.get("signal") or {}
    for candidate in (
        report.get("first_affected_component"),
        rca.get("first_affected_component"),
        incident.get("first_component"),
        signal.get("task"),
        signal.get("component"),
        signal.get("signal"),
    ):
        name = nz.canonical_component(candidate)
        if name:
            return name
    for step in steps:
        if step.get("component"):
            return step["component"]
    return ""


def analyze(ctx: Any) -> dict[str, Any]:
    """Person 2 contract entry point: ctx -> impact."""
    return analyze_detailed(ctx)["impact"]


def analyze_detailed(ctx: Any) -> dict[str, Any]:
    """analyze() plus internal diagnostics for tests and handoff docs."""
    ctx = _as_ctx(ctx)
    report = ctx.get("report") if isinstance(ctx.get("report"), dict) else {}
    rca = report.get("rca") if isinstance(report.get("rca"), dict) else {}
    status = str(report.get("status") or "")

    records = _records(report)
    valid_ids = {r["id"] for r in records}
    id_source = {r["id"]: r for r in records}

    # --- Protect: scan untrusted content, never propagate flagged text. ---
    flags: list[dict[str, str]] = []
    secrets_redacted = 0
    for record in records:
        for text in nz.iter_strings(record["payload"]):
            if len(text) > 20000:
                text = text[:20000]
            for name in nz.scan_injection(text):
                if len(flags) < MAX_FLAGS:
                    flags.append({
                        "evidence_id": record["id"],
                        "source": record["source"],
                        "pattern": name,
                    })
    # Sanitize every free-text field we might echo (causal descriptions etc.).
    steps = _causal_steps(report)
    for step in steps:
        clean, n = nz.sanitize(step["description"])
        step["description"] = clean
        secrets_redacted += n

    # --- Trace impact: recorded dependencies only, cycle-safe. ---
    edges = set(gp.DEFAULT_EDGES)
    edges.update(gp.edges_from_report(report))
    edges.update(gp.edges_from_evidence(records))
    adj = gp.adjacency(edges)
    focus = _focus_component(report, ctx, steps)
    upstream = sorted(gp.ancestors(adj, focus)) if focus else []
    downstream = sorted(gp.descendants(adj, focus)) if focus else []

    # --- Affected components: observed only with citations. ---
    affected: dict[str, dict[str, Any]] = {}

    def add_affected(component: str, status_: str, ids: set[str]) -> None:
        if not component:
            return
        entry = affected.setdefault(component, {"component": component, "status": "possible", "ids": set()})
        entry["ids"].update(i for i in ids if i in valid_ids)
        if status_ == "observed" and entry["ids"]:
            entry["status"] = "observed"

    failure_ids: set[str] = set()
    failure_components: dict[str, set[str]] = {}
    for record in records:
        if not nz.looks_failed(record["payload"]):
            continue
        failure_ids.add(record["id"])
        comp = ""
        payload = record["payload"] if isinstance(record["payload"], dict) else {}
        for key in ("component", "task", "stage", "name"):
            if payload.get(key):
                comp = nz.canonical_component(payload[key])
                break
        if comp:
            failure_components.setdefault(comp, set()).add(record["id"])

    cited_ids: set[str] = set()
    for step in steps:
        step_ids = {i for i in step["ids"] if i in valid_ids}
        cited_ids.update(step_ids)
        if step.get("component"):
            add_affected(step["component"], "observed" if step_ids else "possible", step_ids)

    for key in ("downstream_effects", "affected_consumers"):
        values = rca.get(key) or report.get(key) or []
        if isinstance(values, str):
            values = [values]
        for value in values if isinstance(values, list) else []:
            add_affected(nz.canonical_component(value), "possible", set())

    for comp, ids in failure_components.items():
        add_affected(comp, "observed", ids)

    # Unattributed failure evidence attaches to the focus component.
    if status != "false_alarm":
        unattributed = failure_ids - set().union(*failure_components.values()) if failure_components else failure_ids
        if focus and unattributed:
            add_affected(focus, "observed", unattributed)
        elif focus and not affected:
            add_affected(focus, "possible", cited_ids & valid_ids)

    affected_list = [
        {"component": e["component"], "status": e["status"],
         "evidence_ids": sorted(e["ids"])}
        for e in sorted(affected.values(), key=lambda x: x["component"])
    ]
    if status == "false_alarm":
        affected_list = []

    # --- Compare: timeline, missing evidence, conflicts. ---
    timed: list[tuple[str, int, str]] = []
    seq = 0
    for item in report.get("timeline") or []:
        if isinstance(item, dict):
            ts = nz.norm_ts(item.get("timestamp") or item.get("time") or item.get("at"))
            text = item.get("summary") or item.get("description") or item.get("event") or item.get("message") or ""
            comp = item.get("component")
            clean, _ = nz.sanitize(text)
            label = f"{nz.canonical_component(comp)}: " if comp else ""
            timed.append((ts or "9999", seq, f"{ts or 'unknown'} {label}{clean}".strip()))
        elif isinstance(item, str):
            clean, _ = nz.sanitize(item)
            timed.append(("9999", seq, clean))
        seq += 1
    for record in records:
        locator, _ = nz.sanitize(record["locator"]) if record["locator"] else ("", 0)
        locator = locator[:120]
        tail = f"{record['source']}:{locator}" if locator else record["source"]
        timed.append((record["observed_at"] or "9999", seq,
                      f"{record['observed_at'] or 'unknown'} {tail}"))
        seq += 1
    timed.sort(key=lambda t: (t[0], t[1]))
    timeline = []
    for _, _, text in timed[:MAX_TIMELINE]:
        if text not in timeline:
            timeline.append(text)

    for i, step in enumerate(steps, start=1):
        if step["description"]:
            timeline.append(f"step {i}: {step['description']}")
    for conflict in report.get("contradictions") or []:
        clean, _ = nz.sanitize(conflict if isinstance(conflict, str) else str(conflict))
        if clean:
            timeline.append(f"conflict: {clean}")
    for flag in flags[:5]:
        timeline.append(
            f"security: untrusted {flag['source']} content matched '{flag['pattern']}'; content was not propagated."
        )
    if secrets_redacted:
        timeline.append(f"security: {secrets_redacted} sensitive value(s) redacted before use.")
    timeline = timeline[:MAX_TIMELINE]

    # --- Missing evidence: declared gaps plus explicitly absent sources. ---
    missing = _missing_entries(report, rca)
    if not records:
        missing.append("Evidence records")
    if status != "false_alarm" and not _has_baseline(report, records, rca):
        missing.append("Healthy baseline comparison")
    seen, deduped = set(), []
    for item in missing:
        if item not in seen:
            seen.add(item)
            deduped.append(item)

    # --- Evidence citations used by this assessment. ---
    used_ids = set(cited_ids) | failure_ids
    for entry in affected_list:
        used_ids.update(entry["evidence_ids"])
    impact_ids = sorted(i for i in used_ids if i in valid_ids)

    impact = {
        "timeline": timeline,
        "upstream": upstream,
        "downstream": downstream,
        "affected": affected_list,
        "missing": deduped,
        "evidence_ids": impact_ids,
    }
    return {
        "impact": impact,
        "focus": focus,
        "graph": {
            "nodes": sorted({n for edge in edges for n in edge}),
            "edges": sorted([list(e) for e in edges]),
        },
        "flags": {"injection_attempts": flags, "secrets_redacted": secrets_redacted},
        "missing": deduped,
    }
