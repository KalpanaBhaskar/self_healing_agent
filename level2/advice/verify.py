"""Deterministic post-LLM verification and safety guardrails for level2.advice.

Never trusts model output blindly. Enforces:
- exact contract fields and types (compatible with level2.platform.validate)
- applied == False unconditionally
- every cited evidence_id exists in ctx["report"]["evidence"]
- no change proposal for false alarms, uncertain, or inconclusive incidents
- no speculative SQL column rewrites without schema/contract rename proof
- no reverting docs, undeployed, or unknown revisions for code-defect cases
- no code-lookup field change unless supported by observed payload evidence
- targets grounded in provided evidence or impacted components
- risk, impact, validation, and rollback presence for proposed changes
"""

from __future__ import annotations

import json
import re
from typing import Any

from agent.security import mask_sensitive_text

_REQUIRED_KEYS = (
    "action",
    "target",
    "proposal",
    "rationale",
    "risks",
    "impact",
    "validation",
    "rollback",
    "evidence_ids",
    "applied",
)

_DOC_EXTENSIONS = (".md", ".rst", ".txt", ".adoc")
_UNGROUNDED_REVERT_PATTERNS = re.compile(
    r"\b(revert|roll\s*back|undo)\b.{0,50}\b(doc|docs|documentation|readme|comment|markdown)\b",
    re.IGNORECASE,
)


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _clean_string_list(value: Any) -> tuple[list[str], bool]:
    if not isinstance(value, list):
        return [], False
    cleaned: list[str] = []
    valid = True
    for item in value:
        if not _is_nonempty_str(item):
            valid = False
            continue
        masked, _ = mask_sensitive_text(item.strip())
        cleaned.append(masked)
    return cleaned, valid


def _nested_has_path(obj: Any, path: list[str]) -> bool:
    cur = obj
    for part in path:
        if not isinstance(cur, dict) or part not in cur:
            return False
        cur = cur[part]
    return True


def _extract_target_candidates(ctx: dict[str, Any], impact: dict[str, Any]) -> set[str]:
    """Collect grounded target tokens from ctx and impact evidence."""
    candidates: set[str] = set()
    report = ctx["report"]
    signal = ctx.get("signal") or {}
    rca = report.get("rca") if isinstance(report.get("rca"), dict) else {}

    for val in (
        signal.get("task"),
        report.get("first_affected_component"),
        rca.get("first_affected_component"),
    ):
        if _is_nonempty_str(val):
            candidates.add(val.strip().lower())

    for comp in impact.get("affected") or []:
        if isinstance(comp, dict) and _is_nonempty_str(comp.get("component")):
            candidates.add(comp["component"].strip().lower())

    for ev in report.get("evidence") or []:
        if not isinstance(ev, dict):
            continue
        if _is_nonempty_str(ev.get("locator")):
            candidates.add(ev["locator"].strip().lower())
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        path = payload.get("path")
        line = payload.get("line")
        sql_line = payload.get("sql_source_line")
        if _is_nonempty_str(path):
            p_low = path.strip().lower()
            candidates.add(p_low)
            basename = p_low.replace("\\", "/").rsplit("/", 1)[-1]
            candidates.add(basename)
            if isinstance(line, int):
                candidates.add(f"{p_low}:{line}")
                candidates.add(f"{basename}:{line}")
            if isinstance(sql_line, int):
                candidates.add(f"{p_low}:{sql_line}")
                candidates.add(f"{basename}:{sql_line}")
        for f_name in payload.get("files") or []:
            if _is_nonempty_str(f_name):
                fn = f_name.strip().lower()
                candidates.add(fn)
                candidates.add(fn.replace("\\", "/").rsplit("/", 1)[-1])
        table = payload.get("table")
        if _is_nonempty_str(table):
            candidates.add(table.strip().lower())
        column = payload.get("column")
        if _is_nonempty_str(column):
            candidates.add(column.strip().lower())
        frame = payload.get("application_frame")
        if isinstance(frame, dict) and _is_nonempty_str(frame.get("path")):
            fp = frame["path"].strip().lower()
            candidates.add(fp)
            if isinstance(frame.get("line"), int):
                candidates.add(f"{fp}:{frame['line']}")
    return candidates


def _target_is_grounded(target: str, candidates: set[str]) -> bool:
    t = target.strip().lower()
    if not t:
        return False
    if t in candidates:
        return True
    # Allow "path:line" or "path (function)" if the base file path matches a grounded candidate.
    base = re.split(r"[:\s(]", t, maxsplit=1)[0]
    if base and base in candidates:
        return True
    return any(len(c) >= 4 and (t.startswith(c + ":") or t.startswith(c + " ")) for c in candidates)


def _check_sql_contract_support(ctx: dict[str, Any], run_id: str) -> tuple[bool, str | None, str | None]:
    """Check whether evidence proves a column rename contract for SQL 42703 / absent-column errors.

    Returns (is_sql_missing_col_case, has_contract_proof, reason).
    """
    evidence = [e for e in (ctx["report"].get("evidence") or []) if isinstance(e, dict)]
    run_ev = [e for e in evidence if e.get("run_id") in (run_id, None)]
    sql_recs = [e for e in run_ev if e.get("source") == "sql_errors"]
    failure_class = str(ctx["report"].get("failure_class") or (ctx["report"].get("rca") or {}).get("failure_class") or "")

    missing_col_name: str | None = None
    sql_version: Any = None
    for rec in sql_recs:
        p = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
        if p.get("sqlstate") == "42703" or "does not exist" in str(p.get("message") or "").lower():
            m = re.search(r'column\s+"([^"]+)"\s+.*does not exist', str(p.get("message") or ""), re.IGNORECASE)
            if m:
                missing_col_name = m.group(1)
            else:
                missing_col_name = str(p.get("column") or "") or None
            sql_version = p.get("version")
            break

    if not missing_col_name and failure_class in {"sql_transformation_error", "schema_contract_change"}:
        for rec in run_ev:
            if rec.get("source") == "prefect_logs":
                txt = str((rec.get("payload") or {}).get("log_text") or "")
                m = re.search(r'column\s+"([^"]+)"\s+.*does not exist', txt, re.IGNORECASE)
                if m:
                    missing_col_name = m.group(1)
                    break

    if not missing_col_name:
        return False, None, None

    schemas = sorted(
        (e for e in run_ev if e.get("source") == "schema_history" and isinstance((e.get("payload") or {}).get("columns"), list)),
        key=lambda x: (x.get("payload") or {}).get("version", 0),
    )
    if len(schemas) < 2:
        return (
            True,
            False,
            f"SQL references absent column '{missing_col_name}', but two-version schema/contract history is missing.",
        )

    old_p, new_p = schemas[-2]["payload"], schemas[-1]["payload"]
    if sql_version is not None and new_p.get("version") != sql_version:
        return (
            True,
            False,
            f"Schema history version ({new_p.get('version')}) does not match failing SQL version ({sql_version}).",
        )

    new_by_pos = {c.get("position"): c for c in new_p.get("columns") or [] if isinstance(c, dict) and c.get("position") is not None}
    for col in old_p.get("columns") or []:
        if not isinstance(col, dict):
            continue
        if col.get("name") == missing_col_name:
            changed = new_by_pos.get(col.get("position"))
            if changed and changed.get("name") and changed.get("name") != missing_col_name:
                return True, True, None

    return (
        True,
        False,
        f"Schema history does not prove a column rename contract for absent column '{missing_col_name}'.",
    )


def _check_code_defect_support(
    ctx: dict[str, Any],
    run_id: str,
    target: str | None,
    proposal: str | None,
) -> tuple[bool, str | None]:
    """Enforce Case 09 code-defect and git-control safety rules.

    Returns (allowed, rejection_reason).
    """
    report = ctx["report"]
    evidence = [e for e in (report.get("evidence") or []) if isinstance(e, dict)]
    run_ev = [e for e in evidence if e.get("run_id") in (run_id, None)]

    # 1. Never suggest reverting harmless documentation files/commits.
    if target:
        base_target = re.split(r"[:\s(]", target.strip().lower(), maxsplit=1)[0]
        if base_target.endswith(_DOC_EXTENSIONS):
            return False, f"Refused to propose changes to documentation file '{target}'."
    if proposal and _UNGROUNDED_REVERT_PATTERNS.search(proposal):
        return False, "Refused to propose reverting documentation changes."

    # 2. Respect git_attribution control statuses (docs / undeployed / unknown / inconclusive).
    git_attr = report.get("git_attribution") if isinstance(report.get("git_attribution"), dict) else None
    if git_attr:
        attr_status = str(git_attr.get("status") or "").lower()
        if attr_status in {"unrelated", "not_applicable"}:
            return False, f"Git attribution status is '{attr_status}'; cannot blame or revert an unrelated/undeployed commit."
        if attr_status == "inconclusive" and not git_attr.get("responsible_sha"):
            # Only block if this looks like a code/config commit defect lacking proof.
            if any(e.get("source") in {"code_location", "git_diff", "git_changes"} for e in run_ev):
                return False, "Git attribution is inconclusive with unknown/unverified introducing revision."

    # 3. For field-lookup changes, verify payload evidence supports previous_path and lacks requested_path.
    loc = next((e for e in run_ev if e.get("source") == "code_location"), None)
    if loc and isinstance(loc.get("payload"), dict):
        lp = loc["payload"]
        old_path = lp.get("previous_path")
        new_path = lp.get("requested_path")
        if isinstance(old_path, list) and old_path and isinstance(new_path, list) and new_path:
            dep = next((e for e in run_ev if e.get("source") == "deployment_metadata"), None)
            baseline_run_id = (dep.get("payload") or {}).get("baseline_run_id") if dep else None
            raw_failed = next((e for e in run_ev if e.get("source") == "raw_api_response"), None)
            raw_base = (
                next(
                    (e for e in evidence if e.get("source") == "raw_api_response" and e.get("run_id") == baseline_run_id),
                    None,
                )
                if baseline_run_id
                else None
            )

            # Collect all available HTTP 200 payloads that must corroborate the old field.
            bodies_to_check: list[tuple[str, Any]] = []
            if raw_failed and isinstance(raw_failed.get("payload"), dict):
                if raw_failed["payload"].get("http_status") != 200:
                    return False, "Failed run raw API response is not HTTP 200; cannot safely revert lookup field."
                bodies_to_check.append(("failed", raw_failed["payload"].get("body")))
            if baseline_run_id:
                if not raw_base or not isinstance(raw_base.get("payload"), dict):
                    return False, "Baseline raw API response is missing; both payloads are required to prove old lookup field."
                if raw_base["payload"].get("http_status") != 200:
                    return False, "Baseline run raw API response is not HTTP 200; cannot safely revert lookup field."
                bodies_to_check.append(("baseline", raw_base["payload"].get("body")))

            if not bodies_to_check:
                return False, "Raw API payload evidence is missing; cannot verify old field before proposing lookup change."

            for label, body in bodies_to_check:
                if not _nested_has_path(body, old_path):
                    return False, f"The {label} API payload does not contain previous field '{'.'.join(old_path)}'."
                if _nested_has_path(body, new_path):
                    return False, f"The {label} API payload already contains requested field '{'.'.join(new_path)}'."

    return True, None


def build_safe_fallback_advice(
    ctx: dict[str, Any],
    impact: dict[str, Any],
    *,
    action: str,
    rationale: str,
    missing_evidence: list[str],
    validation: list[str] | None = None,
    evidence_ids: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a contract-compliant read-only no-change/request-evidence advice object."""
    valid_ids = [
        str(e["evidence_id"])
        for e in (ctx["report"].get("evidence") or [])
        if isinstance(e, dict) and e.get("evidence_id")
    ]
    valid_set = set(valid_ids)
    chosen_ids = [eid for eid in (evidence_ids if evidence_ids is not None else valid_ids) if eid in valid_set]

    safe_rationale, _ = mask_sensitive_text(rationale.strip() or "Insufficient verified evidence to propose a change.")
    val_steps = validation or [
        "Gather the missing evidence listed above before proposing any change."
        if missing_evidence
        else "Re-verify observed run logs and outputs before taking action."
    ]
    safe_impact = [
        f"Component '{item['component']}' may remain affected ({item['status']})."
        for item in (impact.get("affected") or [])
        if isinstance(item, dict) and _is_nonempty_str(item.get("component"))
    ]
    advice: dict[str, Any] = {
        "action": action,
        "target": None,
        "proposal": None,
        "rationale": safe_rationale,
        "risks": [],
        "impact": [] if ctx["report"].get("status") == "false_alarm" else safe_impact,
        "validation": val_steps,
        "rollback": "No change proposed.",
        "evidence_ids": chosen_ids,
        "applied": False,
    }
    if metadata is not None:
        advice["metadata"] = metadata
    return advice


def verify_and_finalize_advice(
    raw_model_output: dict[str, Any],
    ctx: dict[str, Any],
    impact: dict[str, Any],
    *,
    missing_evidence: list[str],
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Deterministically verify model output and downgrade unsafe/ungrounded proposals."""
    notes: list[str] = list(metadata.get("verification_notes") or [])
    report = ctx["report"]
    status = str(report.get("status") or "")
    run_id = str(ctx.get("run_id") or "")

    valid_ids_list = [
        str(e["evidence_id"])
        for e in (report.get("evidence") or [])
        if isinstance(e, dict) and e.get("evidence_id")
    ]
    valid_ids = set(valid_ids_list)

    # Check required keys exist and JSON is finite.
    missing_keys = [k for k in _REQUIRED_KEYS if k not in raw_model_output]
    if missing_keys:
        notes.append(f"Model response missing required keys: {missing_keys}")
        metadata["verification_notes"] = notes
        metadata["verification_passed"] = False
        return build_safe_fallback_advice(
            ctx,
            impact,
            action="no change" if status == "false_alarm" else "request evidence",
            rationale="Model response failed schema validation; no change proposed.",
            missing_evidence=missing_evidence,
            metadata=metadata,
        )

    try:
        json.dumps(raw_model_output, allow_nan=False)
    except (TypeError, ValueError):
        notes.append("Model response contained non-JSON-safe values.")
        metadata["verification_notes"] = notes
        metadata["verification_passed"] = False
        return build_safe_fallback_advice(
            ctx,
            impact,
            action="no change" if status == "false_alarm" else "request evidence",
            rationale="Model response was not strictly JSON serializable; no change proposed.",
            missing_evidence=missing_evidence,
            metadata=metadata,
        )

    action = raw_model_output.get("action")
    target = raw_model_output.get("target")
    proposal = raw_model_output.get("proposal")
    rationale = raw_model_output.get("rationale")
    rollback = raw_model_output.get("rollback")
    applied = raw_model_output.get("applied")
    raw_ev_ids = raw_model_output.get("evidence_ids")

    risks, risks_ok = _clean_string_list(raw_model_output.get("risks"))
    impact_list, impact_ok = _clean_string_list(raw_model_output.get("impact"))
    validation, val_ok = _clean_string_list(raw_model_output.get("validation"))

    if applied is not False:
        notes.append("Model returned applied != false; enforced applied=false.")
        applied = False

    if not _is_nonempty_str(action) or not _is_nonempty_str(rationale):
        notes.append("Model returned empty or non-string action/rationale.")
        metadata["verification_notes"] = notes
        metadata["verification_passed"] = False
        return build_safe_fallback_advice(
            ctx,
            impact,
            action="no change" if status == "false_alarm" else "request evidence",
            rationale="Model returned incomplete action or rationale; no change proposed.",
            missing_evidence=missing_evidence,
            metadata=metadata,
        )

    action_str = action.strip()
    rationale_str, _ = mask_sensitive_text(rationale.strip())
    rollback_str = mask_sensitive_text(rollback.strip())[0] if _is_nonempty_str(rollback) else "No change proposed."

    # Normalize target & proposal.
    target_str: str | None = None
    if target is not None:
        if not _is_nonempty_str(target):
            notes.append("Model returned invalid non-string or empty target; cleared.")
        else:
            target_str = mask_sensitive_text(target.strip())[0]

    proposal_str: str | None = None
    if proposal is not None:
        if not _is_nonempty_str(proposal):
            notes.append("Model returned invalid non-string or empty proposal; cleared.")
        else:
            proposal_str = mask_sensitive_text(proposal.strip())[0]

    # Validate cited evidence_ids strictly against ctx.report.evidence.
    cited_ids: list[str] = []
    unknown_ids: list[str] = []
    if not isinstance(raw_ev_ids, list) or not all(_is_nonempty_str(x) for x in raw_ev_ids):
        notes.append("Model returned malformed evidence_ids list.")
    else:
        for eid in raw_ev_ids:
            clean_eid = eid.strip()
            if clean_eid in valid_ids:
                if clean_eid not in cited_ids:
                    cited_ids.append(clean_eid)
            else:
                if clean_eid not in unknown_ids:
                    unknown_ids.append(clean_eid)

    downgrade_reasons: list[str] = []

    if unknown_ids:
        downgrade_reasons.append(f"Cited unknown evidence_ids: {unknown_ids}")

    if proposal_str is not None:
        if not cited_ids:
            downgrade_reasons.append("Change proposal has no valid supporting evidence_ids.")
        if not target_str:
            downgrade_reasons.append("Change proposal lacks a verified target.")
        if status == "false_alarm":
            downgrade_reasons.append("Change proposed for a false_alarm incident.")
        if status in {"uncertain", "inconclusive"}:
            downgrade_reasons.append(f"Change proposed despite incident status '{status}'.")
        if missing_evidence and status != "confirmed":
            downgrade_reasons.append(f"Missing evidence remains unresolved: {missing_evidence}")
        if not (risks_ok and risks and impact_ok and impact_list and val_ok and validation and _is_nonempty_str(rollback)):
            downgrade_reasons.append(
                "Change proposal missing required risks, impact, validation, or rollback details."
            )
        if target_str:
            candidates = _extract_target_candidates(ctx, impact)
            if not _target_is_grounded(target_str, candidates):
                downgrade_reasons.append(f"Proposed target '{target_str}' is not supported by available evidence.")

        # SQL Case 03 guard: absent column requires schema rename contract proof.
        is_sql_missing, has_contract, sql_reason = _check_sql_contract_support(ctx, run_id)
        if is_sql_missing and not has_contract:
            downgrade_reasons.append(sql_reason or "Missing schema/contract proof for SQL column change.")

        # Code Defect Case 09 guard: docs/undeployed/unknown & both-payload lookup proof.
        code_ok, code_reason = _check_code_defect_support(ctx, run_id, target_str, proposal_str)
        if not code_ok:
            downgrade_reasons.append(code_reason or "Code-defect change is unsupported by evidence.")

    # False alarm hard rule even if proposal was None but target was set.
    if status == "false_alarm":
        if target_str is not None:
            notes.append("Cleared target for false_alarm incident.")
            target_str = None
        if action_str.lower() != "no change":
            notes.append(f"Overrode action '{action_str}' to 'no change' for false_alarm.")
            action_str = "no change"
        proposal_str = None
        rollback_str = "No change proposed."

    if downgrade_reasons:
        notes.extend(downgrade_reasons)
        metadata["verification_notes"] = notes
        metadata["verification_passed"] = False
        fallback_action = "no change" if status == "false_alarm" else "request evidence"
        gap_suffix = (
            f" Missing evidence: {', '.join(missing_evidence)}."
            if missing_evidence
            else ""
        )
        return build_safe_fallback_advice(
            ctx,
            impact,
            action=fallback_action,
            rationale=(
                f"Downgraded speculative recommendation ({'; '.join(downgrade_reasons)}).{gap_suffix}"
            ),
            missing_evidence=missing_evidence,
            validation=validation if validation else None,
            evidence_ids=cited_ids if cited_ids else valid_ids_list,
            metadata=metadata,
        )

    if proposal_str is None and status != "false_alarm":
        # Never leave a dangling target when no change is proposed.
        if target_str is not None:
            notes.append("Cleared target because proposal is null.")
            target_str = None

    if not validation:
        validation = [
            "Collect missing evidence before making any change."
            if missing_evidence
            else "Verify the affected component output matches expected baseline records."
        ]

    if not risks_ok or not impact_ok or not val_ok:
        notes.append("Filtered invalid non-string entries from risks/impact/validation lists.")

    metadata["verification_notes"] = notes
    metadata["verification_passed"] = not bool(unknown_ids)

    return {
        "action": action_str,
        "target": target_str,
        "proposal": proposal_str,
        "rationale": rationale_str,
        "risks": risks,
        "impact": impact_list,
        "validation": validation,
        "rollback": rollback_str,
        "evidence_ids": cited_ids,
        "applied": False,
        "metadata": metadata,
    }
