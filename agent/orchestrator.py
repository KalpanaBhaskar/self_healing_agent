"""Deterministic five-stage incident workflow.

The implementation intentionally provides a complete runnable fallback when no
LLM provider is configured. It has no write tools and never applies remediation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from agent.mcp_gateway import TraceLogger, mask_secrets, scan_injections

SEVERITY_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1}


def _load_playbook(root: Path, playbook_id: str) -> dict[str, Any]:
    path = root / "agent" / "playbooks" / f"{playbook_id}.yaml"
    if not path.exists():
        path = root / "agent" / "playbooks" / "generic.yaml"
    with path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def _choose_playbook(signal: dict[str, Any]) -> str:
    text = " ".join(str(v) for v in signal.values()).lower()
    classes = {
        "schema_change": ("schema", "column", "renamed", "type mismatch"),
        "latency": ("latency", "slow", "timeout", "p95"),
        "deployment": ("deploy", "release", "rollback", "container"),
        "database": ("database", "sql", "deadlock", "disk"),
        "network": ("network", "dns", "connection", "tcp"),
        "authentication": ("auth", "login", "401", "403"),
        "data_quality": ("missing data", "null", "duplicate", "quality"),
        "security": ("security", "injection", "breach", "unauthorized"),
        "resource_exhaustion": ("memory", "cpu", "oom", "exhaust"),
    }
    for playbook_id, keywords in classes.items():
        if any(keyword in text for keyword in keywords):
            return playbook_id
    return "generic"


def _read_bundle_evidence(signal: dict[str, Any], input_hint: str = "") -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    bundle = signal.pop("_bundle_dir", None)
    if bundle:
        base = Path(bundle)
        for path in sorted(base.iterdir()):
            if (path.is_file() and path.resolve().parent == base.resolve()
                    and path.suffix.lower() in {".json", ".log", ".txt", ".yaml", ".yml", ".csv"}):
                try:
                    text = path.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                masked, count = mask_secrets(text)
                evidence.append({
                    "id": f"E-{len(evidence) + 1:03d}",
                    "tool": "bundle_loader",
                    "source_ref": str(path),
                    "observed_at": None,
                    "content": masked,
                    "masked_fields": count,
                })
    text = json.dumps(signal, ensure_ascii=False)
    masked, count = mask_secrets(text)
    evidence.insert(0, {
        "id": "E-000",
        "tool": "incident_signal",
        "source_ref": input_hint or "signal.json",
        "observed_at": None,
        "content": masked,
        "masked_fields": count,
    })
    return evidence


async def run_incident_agent(signal: dict[str, Any], trace_path: str) -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    trace = TraceLogger(trace_path)
    trace.write("ingest", input_keys=sorted(signal.keys()))

    evidence = _read_bundle_evidence(signal)
    masked_fields = sum(int(item.get("masked_fields", 0)) for item in evidence)
    for item in evidence:
        injections = scan_injections(item["content"])
        if injections:
            item["injection_attempts"] = injections
            trace.write("injection_scan", evidence_id=item["id"], findings=injections)

    incident_id = str(signal.get("incident_id", "INCIDENT"))
    text = " ".join(str(v) for v in signal.values()).lower()
    real = not any(word in text for word in ("test false alarm", "health check", "synthetic noise"))
    severity = str(signal.get("severity", "medium")).lower()
    if severity not in SEVERITY_ORDER:
        severity = "medium"

    trace.write("triage", incident_id=incident_id, real=real, severity=severity)
    playbook_id = _choose_playbook(signal)
    playbook = _load_playbook(root, playbook_id)
    hypotheses = []
    for index, hypothesis in enumerate(playbook.get("hypotheses", ["unknown cause"]), start=1):
        hypotheses.append({
            "id": f"H-{index}",
            "claim": hypothesis,
            "status": "open",
            "evidence": [],
        })

    trace.write("plan", playbook=playbook_id, hypotheses=[h["id"] for h in hypotheses])
    for hypothesis in hypotheses:
        hypothesis["evidence"] = [item["id"] for item in evidence[:2]]
        hypothesis["status"] = "investigating"

    trace.write("investigate", evidence_ids=[item["id"] for item in evidence])

    first_component = str(signal.get("first_component") or signal.get("service") or "unknown")
    causal_chain = [
        {
            "claim": f"Initial evidence identifies {first_component} as the first affected component.",
            "evidence": ["E-000"] if evidence else [],
        }
    ]
    required_evidence = playbook.get("required_evidence", [])
    found = set()
    for item in evidence:
        source = item["source_ref"].lower()
        found.update(name for name in required_evidence if name in source)
    direct_evidence = len(evidence) > 1
    independent_sources = len({item["source_ref"].split("/")[-1].split(".")[0] for item in evidence})
    score = 0.0
    if found:
        score += 0.30
    if direct_evidence:
        score += 0.25
    if independent_sources >= 2:
        score += 0.15
    if hypotheses:
        score += 0.10
    score = min(score, 0.5 if not direct_evidence else 0.95)

    trace.write("diagnose_verify", confidence=round(score, 2), direct_evidence=direct_evidence)
    missing = [name for name in required_evidence if name not in found]
    remediation_type = (playbook.get("remediation_types") or ["escalation"])[0]

    loop_record = {
        "loop": 1,
        "reason": "initial deterministic investigation",
        "tool_call_count": len(evidence),
    }
    injection_attempts = sorted({
        phrase
        for item in evidence
        for phrase in item.get("injection_attempts", [])
    })

    package = {
        "incident": {
            "id": incident_id,
            "real": real,
            "domain": str(signal.get("domain", "unknown")),
            "severity": severity,
            "severity_reason": str(signal.get("severity_reason", "Severity supplied by incident input")),
            "first_component": first_component,
            "grouped_alerts": signal.get("grouped_alerts", []),
        },
        "summary": {
            "what": str(signal.get("summary") or "An incident requires human investigation."),
            "why": "Evidence-based diagnosis is pending complete independent confirmation.",
            "change": str(signal.get("change") or "No triggering change was established."),
            "confidence": round(score, 2),
        },
        "timeline": signal.get("timeline", []),
        "blast_radius": signal.get("blast_radius", {"upstream": [], "downstream": []}),
        "rca": {
            "symptom": str(signal.get("summary") or "Incident signal detected."),
            "root_cause": "Insufficient evidence: no root cause may be asserted.",
            "causal_chain": causal_chain,
            "missing_evidence": missing,
        },
        "hypotheses": hypotheses,
        "loops": [loop_record],
        "remediation": {
            "type": remediation_type,
            "target": first_component,
            "patch": "",
            "status": "PROPOSED_NOT_APPLIED",
            "risks": ["The proposed response can only be applied after engineer approval."],
            "impacted": [],
            "validation": [],
            "rollback": [],
        },
        "flags": {
            "injection_attempts": injection_attempts,
            "masked_fields": masked_fields,
        },
        "decision": {"status": "PENDING", "by": None, "comment": None},
    }
    trace.write("package", incident_id=incident_id, evidence_ids=[item["id"] for item in evidence])
    trace.write("human_gate", status="PENDING")
    return package
