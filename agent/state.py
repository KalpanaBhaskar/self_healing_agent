"""Structured Pydantic models and LangGraph InvestigationState for Person 03."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 Z format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class EvidenceRecord(BaseModel):
    """Shared evidence record format per Team_Work_Split.pdf p.6 & Build Guide p.6."""

    evidence_id: str
    source: str
    run_id: str
    observed_at: str
    locator: str
    payload: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    """Shared tool response contract per Team_Work_Split.pdf p.6."""

    records: list[EvidenceRecord] = Field(default_factory=list)
    missing_reason: str | None = None


class IncidentSignal(BaseModel):
    """Normalized abnormal incident signal received by run_incident_agent."""

    incident_id: str
    alert_id: str | None = None
    run_id: str
    task: str | None = None
    city: str | None = None
    signal: str
    timestamp: str
    related_alerts: list[dict[str, Any]] = Field(default_factory=list)
    freshness_lag_minutes: float | None = None
    healthy_run_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class SecurityFlag(BaseModel):
    """Flag raised when untrusted data contains prompt-injection or sensitive patterns."""

    flag_type: Literal["prompt_injection", "secret_redacted", "read_only_denied"]
    severity: Literal["low", "medium", "high"] = "medium"
    evidence_id: str | None = None
    source: str | None = None
    description: str
    matched_excerpt: str | None = None


class Hypothesis(BaseModel):
    """A testable competing explanation tracked across investigation rounds."""

    hypothesis_id: str
    cause_id: str
    failure_class: str
    statement: str
    required_evidence: list[str] = Field(default_factory=list)
    supporting_conditions: list[str] = Field(default_factory=list)
    rejection_conditions: list[str] = Field(default_factory=list)
    status: Literal["open", "supported", "rejected", "inconclusive"] = "open"
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    missing_evidence_tools: list[str] = Field(default_factory=list)
    score: float = 0.0
    reasoning: str = ""


class TimelineEvent(BaseModel):
    """Single chronological event reconstructed from retrieved evidence."""

    timestamp: str
    component: str
    event_type: str
    summary: str
    evidence_id: str | None = None
    run_id: str | None = None
    status: str | None = None


class CausalStep(BaseModel):
    """Single grounded step in the causal chain; must cite retrieved evidence IDs."""

    step: int
    role: Literal["root_cause", "trigger", "immediate_failure", "symptom", "downstream_effect"]
    component: str
    description: str
    evidence_ids: list[str] = Field(default_factory=list)


class ConfidenceBreakdown(BaseModel):
    """Heuristic confidence breakdown aligned with Build Guide p.14 (not a calibrated probability)."""

    required_evidence_score: float = 0.0       # max 0.30
    direct_causal_evidence_score: float = 0.0  # max 0.25
    timeline_dependency_score: float = 0.0     # max 0.20
    independent_agreement_score: float = 0.0   # max 0.15
    rejected_alternatives_score: float = 0.0   # max 0.10
    raw_total: float = 0.0
    cap_applied: float | None = None
    cap_reasons: list[str] = Field(default_factory=list)
    final_confidence: float = 0.0
    disclaimer: str = "Heuristic evidence-coverage score, not a calibrated probability."


class VerificationResult(BaseModel):
    """Output of Stage 5 (RCA Verification)."""

    passed: bool = False
    valid_evidence_ids: list[str] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    causal_chain_valid: bool = False
    blames_commit_without_proof: bool = False
    needs_more_evidence: bool = False
    needs_re_evaluation: bool = False
    recommended_action: Literal["finalize", "investigate_more", "re_evaluate", "mark_inconclusive"] = "finalize"
    notes: list[str] = Field(default_factory=list)


class UsageStats(BaseModel):
    """Execution usage totals for reproducibility and budget accounting."""

    model_provider: str = "simulated"
    model_name: str = "simulated-rca-v1"
    prompt_version: str = "rca-prompts-v1.0"
    seed: int = 42
    temperature: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    llm_calls: int = 0
    tool_calls: int = 0
    tool_calls_denied: int = 0
    investigation_rounds: int = 0
    re_evaluations: int = 0
    duration_seconds: float = 0.0


class RCADetails(BaseModel):
    """Nested RCA section preserving starter approval package compatibility."""

    symptom: str
    immediate_failure: str
    root_cause: str
    failure_class: str
    domain: str
    first_affected_component: str
    downstream_effects: list[str] = Field(default_factory=list)
    causal_chain: list[dict[str, Any]] = Field(default_factory=list)
    confidence: float
    confidence_breakdown: dict[str, Any] = Field(default_factory=dict)
    supporting_hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    rejected_hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    verification: dict[str, Any] = Field(default_factory=dict)
    run_comparison: dict[str, Any] = Field(default_factory=dict)


class RCAPackage(BaseModel):
    """Top-level Level 1 RCA package compatible with Team_Work_Split p.6 and Build Guide p.16."""

    # Core identifiers & status
    incident_id: str
    alert_id: str | None = None
    run_id: str
    level: Literal["level_1"] = "level_1"
    status: Literal["confirmed", "uncertain", "inconclusive", "false_alarm"]
    approval_status: Literal["pending_review", "not_required_false_alarm"] = "pending_review"
    applied: bool = False  # Hard rule: agent NEVER applies changes.
    generated_at: str = Field(default_factory=utc_now_iso)

    # Top-level Build Guide p.16 summary fields
    severity: Literal["low", "medium", "high", "critical"]
    severity_justification: str
    domain: str
    failure_class: str
    first_affected_component: str
    root_cause: str
    causal_chain: list[str] = Field(default_factory=list)
    confidence: float
    evidence_ids: list[str] = Field(default_factory=list)
    impact: str
    rejected_hypotheses: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    trace_ref: str

    # Structured Team_Work_Split p.6 & detailed dashboard fields
    signal: dict[str, Any] = Field(default_factory=dict)
    grouped_alerts: list[dict[str, Any]] = Field(default_factory=list)
    is_false_alarm: bool = False
    false_alarm_reason: str | None = None
    symptom: str
    affected_consumers: list[str] = Field(default_factory=list)
    classification_reasoning: str = ""
    playbook_used: str = "generic_fallback"
    rca: RCADetails
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    timeline: list[dict[str, Any]] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    security_flags: list[dict[str, Any]] = Field(default_factory=list)
    read_only_enforced: bool = True
    usage: dict[str, Any] = Field(default_factory=dict)
    remediation_note: str = (
        "Level 1 scope ends at diagnosis (Observe -> Detect -> Diagnose). "
        "No remediation patch has been generated, committed, or applied."
    )


class InvestigationState(TypedDict, total=False):
    """Shared LangGraph state threaded through all investigation nodes."""

    # Input & triage
    raw_signal: dict[str, Any]
    incident: dict[str, Any]
    incident_id: str
    grouped_alerts: list[dict[str, Any]]
    is_false_alarm: bool
    false_alarm_reason: str | None
    affected_task: str
    affected_component: str
    severity: str
    severity_justification: str
    affected_consumers: list[str]
    freshness_breached: bool

    # Classification & playbook
    failure_class: str
    domain: str
    classification_reasoning: str
    alternative_classes: list[str]
    playbook_name: str
    playbook: dict[str, Any]

    # Planning & evidence
    hypotheses: list[dict[str, Any]]
    planned_tool_calls: list[dict[str, Any]]
    executed_tool_calls: list[dict[str, Any]]
    attempted_tool_keys: list[str]
    evidence: list[dict[str, Any]]
    missing_evidence: list[dict[str, Any]]
    healthy_baseline_run_id: str | None

    # Analysis
    run_comparison: dict[str, Any]
    timeline: list[dict[str, Any]]
    first_affected_component: str
    downstream_effects: list[str]
    contradictions: list[str]

    # Diagnosis & verification
    symptom: str
    immediate_failure: str
    root_cause: str
    causal_chain: list[dict[str, Any]]
    confidence: float
    confidence_breakdown: dict[str, Any]
    verification: dict[str, Any]

    # Loop & budget control
    round_number: int
    re_evaluation_count: int
    tool_call_count: int
    tool_calls_denied: int
    start_time_monotonic: float
    budget_exhausted: bool
    budget_stop_reason: str | None
    status: str

    # Tracing, security, usage & final output
    trace_path: str
    security_flags: list[dict[str, Any]]
    usage: dict[str, Any]
    final_package: dict[str, Any]
    report_path: str | None
