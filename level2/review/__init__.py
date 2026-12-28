"""Person 04 Level 2 review packager.

Combines validated handoff objects from Persons 01, 02, and 03 into the
standardized approval package without modifying upstream data or executing
any remediation.
"""

from __future__ import annotations

from copy import deepcopy
import json
from typing import Any

_VALID_REPORT_STATUSES = ("confirmed", "uncertain", "inconclusive", "false_alarm")
_VALID_IMPACT_STATUSES = ("observed", "possible")


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def _mapping(obj: Any, keys: str) -> None:
    _require(isinstance(obj, dict), "Expected a JSON object")
    for key in keys.split():
        _require(key in obj, f"Missing {key}")


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _strings(values: Any) -> bool:
    return isinstance(values, list) and all(_text(item) for item in values)


def _references(obj: dict[str, Any], valid_ids: set[str]) -> None:
    refs = obj.get("evidence_ids")
    _require(_strings(refs) and set(refs) <= valid_ids, "Invalid evidence_ids")


def _validate_ctx(ctx: dict[str, Any]) -> set[str]:
    _mapping(ctx, "incident_id run_id version signal report review_question")
    _require(type(ctx["version"]) is int and ctx["version"] >= 1, "Invalid version")
    _require(
        ctx["review_question"] is None or _text(ctx["review_question"]),
        "Invalid review_question",
    )

    report = ctx["report"]
    _mapping(report, "incident_id run_id signal status evidence applied read_only_enforced")
    _mapping(ctx["signal"], "run_id signal")
    _require(_text(ctx["signal"]["signal"]), "Invalid signal")
    _require(
        ctx["signal"] == report["signal"] and ctx["signal"]["run_id"] == ctx["run_id"],
        "Signal mismatch",
    )
    for key in ("incident_id", "run_id"):
        _require(_text(ctx[key]) and ctx[key] == report[key], f"Invalid {key}")

    _require(
        report["applied"] is False and report["read_only_enforced"] is True,
        "Unsafe report",
    )
    _require(report["status"] in _VALID_REPORT_STATUSES, "Invalid status")
    _require(isinstance(report["evidence"], list), "Invalid evidence")

    evidence_ids: set[str] = set()
    for item in report["evidence"]:
        _mapping(item, "evidence_id source payload")
        evidence_id = item["evidence_id"]
        _require(
            _text(evidence_id) and evidence_id not in evidence_ids,
            "Duplicate or empty evidence ID",
        )
        evidence_ids.add(evidence_id)

    rca = report.get("rca", {})
    if isinstance(rca, dict) and "causal_chain" in rca:
        chain = rca["causal_chain"]
        _require(isinstance(chain, list), "causal_chain must be a list")
        for step in chain:
            _mapping(step, "")
            _references(step, evidence_ids)

    return evidence_ids


def _validate_impact(impact: dict[str, Any], evidence_ids: set[str]) -> None:
    _mapping(impact, "timeline upstream downstream affected missing evidence_ids")
    for key in ("timeline", "upstream", "downstream", "affected", "missing"):
        _require(isinstance(impact[key], list), f"{key} must be a list")
    _references(impact, evidence_ids)

    for item in impact["affected"]:
        _mapping(item, "component status evidence_ids")
        _require(
            _text(item["component"]) and item["status"] in _VALID_IMPACT_STATUSES,
            "Invalid impact",
        )
        _references(item, evidence_ids)
        _require(
            item["status"] != "observed" or bool(item["evidence_ids"]),
            "Uncited observed impact",
        )


def _validate_advice(
    advice: dict[str, Any],
    report_status: str,
    evidence_ids: set[str],
) -> None:
    _mapping(
        advice,
        "action target proposal rationale risks impact validation rollback evidence_ids applied",
    )
    _require(advice["applied"] is False, "Unsafe advice")
    _references(advice, evidence_ids)

    for key in ("risks", "impact", "validation"):
        _require(_strings(advice[key]), f"Invalid {key}")
    for key in ("action", "rationale", "rollback"):
        _require(_text(advice[key]), f"Invalid {key}")

    if advice["proposal"] is not None:
        _require(
            bool(advice["target"]) and bool(advice["evidence_ids"]),
            "Unverified change target",
        )
        _require(
            report_status != "false_alarm",
            "Change proposed for false alarm",
        )


def package(ctx: dict, impact: dict, advice: dict) -> dict:
    """Validate and package ctx, impact, and advice into the Level 2 approval package.

    Preserves all three upstream objects via deep copy and never approves,
    applies, or executes any remediation.
    """
    evidence_ids = _validate_ctx(ctx)
    _validate_impact(impact, evidence_ids)
    _validate_advice(advice, ctx["report"]["status"], evidence_ids)

    try:
        json.dumps([ctx, impact, advice], allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Inputs must be JSON-serializable without NaN/Infinity: {exc}") from exc

    approval_status = (
        "not_required_false_alarm"
        if ctx["report"]["status"] == "false_alarm"
        else "pending_review"
    )

    return {
        "ctx": deepcopy(ctx),
        "impact": deepcopy(impact),
        "advice": deepcopy(advice),
        "version": ctx["version"],
        "approval_status": approval_status,
        "applied": False,
    }
