"""Main orchestration for Level 2 Person 3 AI Recommendations (`advise`)."""

from __future__ import annotations

from copy import deepcopy
import time
from typing import Any

from level2.advice.client import AdviceClientError, GroqAdviceClient
from level2.advice.config import AdviceConfig
from level2.advice.prompts import PROMPT_VERSION, USER_PROMPT_TEMPLATE
from level2.advice.sanitize import sanitize_context_for_llm
from level2.advice.verify import build_safe_fallback_advice, verify_and_finalize_advice
from level2.platform import validate


def _build_user_prompt(sanitized: dict[str, Any]) -> str:
    return USER_PROMPT_TEMPLATE.format(
        incident_meta_json=sanitized["incident_meta_json"],
        evidence_ids_json=sanitized["evidence_ids_json"],
        missing_evidence_json=sanitized["missing_evidence_json"],
        impact_summary_json=sanitized["impact_summary_json"],
        review_question_block=sanitized["review_question_block"],
        evidence_block=sanitized["evidence_block"],
    )


def advise(
    ctx: dict[str, Any],
    impact: dict[str, Any],
    *,
    config: AdviceConfig | None = None,
    client: GroqAdviceClient | None = None,
) -> dict[str, Any]:
    """Generate a validated, read-only Level 2 recommendation from ctx and impact.

    Parameters
    ----------
    ctx:
        Handoff context produced by Person 1 (`level2.platform.context`).
    impact:
        Impact analysis dictionary produced by Person 2 (`level2.evidence.analyze`).
    config:
        Optional `AdviceConfig` override (defaults to env-based configuration).
    client:
        Optional `GroqAdviceClient` override for dependency injection / offline tests.

    Returns
    -------
    dict
        Contract-compliant advice dictionary with `applied=False`.
    """
    start = time.monotonic()
    ctx_copy = deepcopy(ctx)
    impact_copy = deepcopy(impact)

    # Validate incoming handoff before calling the model.
    validate(ctx_copy, impact_copy)

    cfg = config or (client.config if client is not None else AdviceConfig())
    active_client = client or GroqAdviceClient(cfg)

    sanitized = sanitize_context_for_llm(
        ctx_copy,
        impact_copy,
        max_evidence_chars=cfg.max_evidence_chars,
    )
    user_prompt = _build_user_prompt(sanitized)
    if ctx_copy["report"]["status"] in {"uncertain", "inconclusive"}:
        user_prompt += (
            "\nThe current diagnosis is unresolved. Explain what can be proven and what is "
            "still missing. Do not suggest a patch. Both target and proposal MUST be JSON null."
        )
    elif ctx_copy["report"]["status"] == "confirmed":
        user_prompt += (
            "\nFor a proposed change, copy an exact component name, file path or task identifier "
            "from the supplied evidence as the target, without embellishment. A permission denial "
            "alone does not establish entitlement. Seek policy evidence before proposing a grant."
        )

    if ctx_copy["report"].get("failure_class") == "auth_permissions_connectivity":
        user_prompt += (
            "\nAn observed grant or revocation is history, not authorization. Unless an explicit "
            "current policy establishing intended access is supplied, do not propose permission changes. "
            "Explain the failure, request the approved policy and specify a read-only check. "
            "Use JSON null for both target and proposal in that situation."
        )

    metadata: dict[str, Any] = {
        "model_name": cfg.model_name,
        "prompt_version": cfg.prompt_version or PROMPT_VERSION,
        "token_usage": {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        },
        "tools_used": ["groq_chat_completions"],
        "duration_seconds": 0.0,
        "retry_count": 0,
        "missing_evidence": sanitized["missing_evidence"],
        "redacted_fields": sanitized["redacted_fields"],
        "security_flags": sanitized["security_flags"],
        "verification_notes": [],
        "verification_passed": False,
        "error": None,
    }

    try:
        result = active_client.complete_json(user_prompt)
    except AdviceClientError as exc:
        metadata["duration_seconds"] = round(time.monotonic() - start, 4)
        metadata["retry_count"] = exc.retry_count
        metadata["error"] = f"{type(exc).__name__}: {exc}"
        metadata["verification_notes"].append("Groq call failed; returned safe fallback without proposing a change.")
        status = str(ctx_copy["report"].get("status") or "")
        advice = build_safe_fallback_advice(
            ctx_copy,
            impact_copy,
            action="no change" if status == "false_alarm" else "request evidence",
            rationale=(
                f"Unable to generate an AI recommendation ({type(exc).__name__}). "
                "No change proposed pending retry or human review."
            ),
            missing_evidence=sanitized["missing_evidence"],
            metadata=metadata,
        )
        validate(ctx_copy, impact_copy, advice)
        return advice

    metadata["model_name"] = result.model_name
    metadata["prompt_version"] = result.prompt_version
    metadata["token_usage"] = {
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "total_tokens": result.total_tokens,
    }
    metadata["retry_count"] = result.retry_count
    metadata["duration_seconds"] = round(time.monotonic() - start, 4)

    advice = verify_and_finalize_advice(
        result.data,
        ctx_copy,
        impact_copy,
        missing_evidence=sanitized["missing_evidence"],
        metadata=metadata,
    )

    # Final strict contract gate against Person 1's validator.
    validate(ctx_copy, impact_copy, advice)
    return advice
