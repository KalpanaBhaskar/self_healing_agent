"""Evidence sanitization, secret redaction, and prompt-injection framing for level2.advice.

Reuses Level 1 security utilities from `agent.security`.
"""

from __future__ import annotations

import json
import re
from typing import Any

from agent.security import (
    mask_sensitive_data,
    mask_sensitive_text,
    scan_payload_for_injection,
    wrap_untrusted_data,
)

# Keys whose values should be stripped/redacted before sending context to an LLM.
_SENSITIVE_CONTAINER_KEYS = re.compile(
    r"^(env|environ|environment_variables|env_vars|secrets?|credentials?|"
    r"api_keys?|tokens?|passwords?|auth_headers?|cookies?|dsn|database_url)$",
    re.IGNORECASE,
)

_MAX_FIELD_STRING = 800
_MAX_EXCERPT_CHARS = 1200


def _prune_sensitive_and_trim(obj: Any, redacted_hits: list[str], depth: int = 0) -> Any:
    """Recursively strip sensitive containers, mask secrets, and cap overly large strings."""
    if depth > 8:
        return "[TRUNCATED:DEPTH]"
    if isinstance(obj, str):
        masked, hits = mask_sensitive_text(obj)
        redacted_hits.extend(hits)
        if len(masked) > _MAX_FIELD_STRING:
            return masked[:_MAX_FIELD_STRING] + "...[TRUNCATED]"
        return masked
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            if _SENSITIVE_CONTAINER_KEYS.search(key_str):
                cleaned[key_str] = "[REDACTED:SENSITIVE_KEY]"
                redacted_hits.append(f"stripped:{key_str.lower()}")
                continue
            cleaned[key_str] = _prune_sensitive_and_trim(v, redacted_hits, depth + 1)
        return cleaned
    if isinstance(obj, list):
        return [_prune_sensitive_and_trim(item, redacted_hits, depth + 1) for item in obj[:50]]
    return obj


def _compact_evidence_record(record: dict[str, Any], redacted_hits: list[str]) -> dict[str, Any]:
    """Keep only investigation-relevant, sanitized fields from a single evidence record."""
    source = str(record.get("source") or "")
    payload = record.get("payload") if isinstance(record.get("payload"), dict) else {}
    safe_payload = _prune_sensitive_and_trim(payload, redacted_hits)
    # Double-pass through Level 1 recursive masking for exact parity with Level 1 security rules.
    safe_payload, mask_hits = mask_sensitive_data(safe_payload)
    redacted_hits.extend(mask_hits)

    if source in {"git_diff", "git_source", "git_config"} and isinstance(safe_payload, dict):
        for blob_key in ("diff", "excerpt"):
            val = safe_payload.get(blob_key)
            if isinstance(val, str) and len(val) > _MAX_EXCERPT_CHARS:
                safe_payload[blob_key] = val[:_MAX_EXCERPT_CHARS] + "...[TRUNCATED]"

    compact: dict[str, Any] = {
        "evidence_id": record.get("evidence_id"),
        "source": source,
        "run_id": record.get("run_id"),
        "payload": safe_payload,
    }
    if record.get("locator"):
        loc_text, hits = mask_sensitive_text(str(record["locator"]))
        redacted_hits.extend(hits)
        compact["locator"] = loc_text
    if record.get("observed_at"):
        compact["observed_at"] = record["observed_at"]
    return compact


def sanitize_context_for_llm(
    ctx: dict[str, Any],
    impact: dict[str, Any],
    *,
    max_evidence_chars: int = 12000,
) -> dict[str, Any]:
    """Build sanitized, untrusted-data-framed prompt inputs and security metadata."""
    report = ctx["report"]
    redacted_hits: list[str] = []
    security_flags: list[dict[str, Any]] = []

    raw_evidence: list[dict[str, Any]] = list(report.get("evidence") or [])
    evidence_ids = [str(e["evidence_id"]) for e in raw_evidence if isinstance(e, dict) and e.get("evidence_id")]

    compact_evidence: list[dict[str, Any]] = []
    for rec in raw_evidence:
        if not isinstance(rec, dict):
            continue
        eid = str(rec.get("evidence_id") or "")
        src = str(rec.get("source") or "")
        flags = scan_payload_for_injection(rec.get("payload"), evidence_id=eid or None, source=src or None)
        security_flags.extend(f.model_dump() for f in flags)
        compact_evidence.append(_compact_evidence_record(rec, redacted_hits))

    # Give each source a share of the prompt, including baseline records at the end.
    def encode(value):
        return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))

    evidence_json = encode(compact_evidence)
    if len(evidence_json) > max_evidence_chars:
        rows = [{"id": e["evidence_id"], "source": e["source"],
                 "run": "current" if e["run_id"] == ctx["run_id"] else e["run_id"],
                 "data": ""} for e in compact_evidence]
        remaining = max(0, max_evidence_chars - len(encode(rows)))
        ordered = sorted(enumerate(compact_evidence), key=lambda pair: len(encode(pair[1]["payload"])))
        for position, (index, record) in enumerate(ordered):
            payload = record["payload"]
            row = rows[index]
            share = remaining // (len(rows) - position)
            if len(encode(payload)) <= share:
                row["data"] = payload
            else:
                row["data"] = encode(payload)[:max(0, share - 42)] + "...[truncated]"
            remaining = max(0, remaining - len(encode(row["data"])))
        evidence_json = encode(rows)
        if len(evidence_json) > max_evidence_chars:
            evidence_json = evidence_json[:max_evidence_chars] + "...[TRUNCATED_FOR_BUDGET]"

    rca = report.get("rca") if isinstance(report.get("rca"), dict) else {}
    raw_root_cause, hits = mask_sensitive_text(str(report.get("root_cause") or rca.get("root_cause") or ""))
    redacted_hits.extend(hits)
    raw_git_attr = report.get("git_attribution")
    safe_git_attr = _prune_sensitive_and_trim(raw_git_attr, redacted_hits) if isinstance(raw_git_attr, dict) else None

    incident_meta = {
        "incident_id": ctx.get("incident_id"),
        "run_id": ctx.get("run_id"),
        "version": ctx.get("version"),
        "signal": _prune_sensitive_and_trim(ctx.get("signal"), redacted_hits),
        "status": report.get("status"),
        "severity": report.get("severity"),
        "domain": report.get("domain") or rca.get("domain"),
        "failure_class": report.get("failure_class") or rca.get("failure_class"),
        "first_affected_component": report.get("first_affected_component") or rca.get("first_affected_component"),
        "confidence": report.get("confidence", rca.get("confidence")),
        "root_cause": raw_root_cause,
        "contradictions": _prune_sensitive_and_trim(
            report.get("contradictions") or rca.get("contradictions") or [],
            redacted_hits,
        ),
        "git_attribution": safe_git_attr,
        "causal_chain": _prune_sensitive_and_trim(rca.get("causal_chain") or [], redacted_hits),
    }

    missing_combined: list[str] = []
    for item in list(report.get("missing_evidence") or []) + list(rca.get("missing_evidence") or []) + list(impact.get("missing") or []):
        text_item = item if isinstance(item, str) else json.dumps(item, default=str)
        text_item, hits = mask_sensitive_text(text_item)
        redacted_hits.extend(hits)
        if text_item and text_item not in missing_combined:
            missing_combined.append(text_item)

    impact_summary = {
        "timeline": _prune_sensitive_and_trim(impact.get("timeline") or [], redacted_hits),
        "upstream": _prune_sensitive_and_trim(impact.get("upstream") or [], redacted_hits),
        "downstream": _prune_sensitive_and_trim(impact.get("downstream") or [], redacted_hits),
        "affected": _prune_sensitive_and_trim(impact.get("affected") or [], redacted_hits),
        "missing": missing_combined,
        "evidence_ids": [eid for eid in (impact.get("evidence_ids") or []) if eid in evidence_ids],
    }

    if len(encode(impact_summary["timeline"])) > 750:
        timeline = impact_summary["timeline"]
        impact_summary["timeline"] = timeline[:1] + ["...timeline shortened..."] + timeline[-2:]

    review_question = ctx.get("review_question")
    if review_question:
        rq_flags = scan_payload_for_injection(review_question, evidence_id=None, source="review_question")
        security_flags.extend(f.model_dump() for f in rq_flags)
        review_question_block = wrap_untrusted_data("review_question", str(review_question))
    else:
        review_question_block = "None"

    return {
        "incident_meta_json": json.dumps(incident_meta, ensure_ascii=False, default=str),
        "evidence_ids": evidence_ids,
        "evidence_ids_json": json.dumps(evidence_ids, ensure_ascii=False),
        "missing_evidence": missing_combined,
        "missing_evidence_json": json.dumps(missing_combined, ensure_ascii=False),
        "impact_summary_json": json.dumps(impact_summary, ensure_ascii=False, default=str),
        "review_question_block": review_question_block,
        "evidence_block": wrap_untrusted_data("evidence", evidence_json),
        "redacted_fields": sorted(set(redacted_hits)),
        "security_flags": security_flags,
    }
