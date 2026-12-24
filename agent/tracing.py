"""JSONL investigation TraceLogger preserving a clean, drop-in interface."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from agent.security import mask_sensitive_data
from agent.state import UsageStats, utc_now_iso


class TraceLogger:
    """Writes one JSON event per line (JSONL) and tracks usage/tool/budget metrics.

    Designed to stay compatible with a starter TraceLogger interface:
    callers may use `log_event(stage, event_type, ...)` or `log(event_type, data)`.
    """

    def __init__(
        self,
        trace_path: str | Path,
        incident_id: str,
        model_provider: str = "simulated",
        model_name: str = "simulated-rca-v1",
        prompt_version: str = "rca-prompts-v1.0",
        seed: int = 42,
        temperature: float = 0.0,
    ) -> None:
        self.trace_path = Path(trace_path)
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        # Start a clean trace file for each run of the agent.
        self.trace_path.write_text("", encoding="utf-8")
        self.incident_id = incident_id
        self._start = time.monotonic()
        self._seq = 0
        self.usage = UsageStats(
            model_provider=model_provider,
            model_name=model_name,
            prompt_version=prompt_version,
            seed=seed,
            temperature=temperature,
        )

    def log_event(
        self,
        stage: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """Append one masked JSON event line to the JSONL trace file."""
        self._seq += 1
        data: dict[str, Any] = {}
        if payload:
            data.update(payload)
        if extra:
            data.update(extra)
        masked_data, _ = mask_sensitive_data(data)

        event = {
            "seq": self._seq,
            "timestamp": utc_now_iso(),
            "incident_id": self.incident_id,
            "stage": stage,
            "event_type": event_type,
            "elapsed_seconds": round(time.monotonic() - self._start, 4),
            "data": masked_data,
        }
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    def log(self, event_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        """Backward-compatible generic logging method."""
        stage = (data or {}).get("stage", "agent")
        return self.log_event(stage=stage, event_type=event_type, payload=data)

    def record_tool_call(
        self,
        stage: str,
        tool_name: str,
        args: dict[str, Any],
        records_count: int,
        evidence_ids: list[str],
        missing_reason: str | None = None,
        denied: bool = False,
        deny_reason: str | None = None,
    ) -> None:
        """Record an evidence tool invocation (or denied read-only violation)."""
        if denied:
            self.usage.tool_calls_denied += 1
            self.log_event(
                stage=stage,
                event_type="tool_call_denied",
                tool_name=tool_name,
                args=args,
                deny_reason=deny_reason,
            )
            return
        self.usage.tool_calls += 1
        self.log_event(
            stage=stage,
            event_type="tool_call",
            tool_name=tool_name,
            args=args,
            records_count=records_count,
            evidence_ids=evidence_ids,
            missing_reason=missing_reason,
        )

    def record_llm_usage(
        self,
        stage: str,
        prompt_tokens: int,
        completion_tokens: int,
        operation: str,
    ) -> None:
        """Accumulate model call and token counts and emit a usage event."""
        self.usage.llm_calls += 1
        self.usage.prompt_tokens += int(prompt_tokens)
        self.usage.completion_tokens += int(completion_tokens)
        self.usage.total_tokens = self.usage.prompt_tokens + self.usage.completion_tokens
        self.log_event(
            stage=stage,
            event_type="model_usage",
            operation=operation,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens_so_far=self.usage.total_tokens,
            llm_calls_so_far=self.usage.llm_calls,
        )

    def record_hypotheses(self, stage: str, event_type: str, hypotheses: list[dict[str, Any]]) -> None:
        """Record created, updated, or rejected hypotheses."""
        compact = [
            {
                "hypothesis_id": h.get("hypothesis_id"),
                "cause_id": h.get("cause_id"),
                "status": h.get("status"),
                "score": h.get("score"),
                "supporting_evidence_ids": h.get("supporting_evidence_ids", []),
                "contradicting_evidence_ids": h.get("contradicting_evidence_ids", []),
                "reasoning": h.get("reasoning", ""),
            }
            for h in hypotheses
        ]
        self.log_event(stage=stage, event_type=event_type, hypotheses=compact)

    def record_confidence(
        self,
        stage: str,
        previous_confidence: float | None,
        new_confidence: float,
        breakdown: dict[str, Any],
    ) -> None:
        """Record confidence updates and heuristic breakdown."""
        self.log_event(
            stage=stage,
            event_type="confidence_update",
            previous_confidence=previous_confidence,
            new_confidence=round(new_confidence, 4),
            breakdown=breakdown,
        )

    def record_loop(self, stage: str, round_number: int, reason: str, target_node: str) -> None:
        """Record an investigation or re-evaluation loop transition."""
        self.usage.investigation_rounds = max(self.usage.investigation_rounds, round_number)
        self.log_event(
            stage=stage,
            event_type="investigation_loop",
            round_number=round_number,
            reason=reason,
            target_node=target_node,
        )

    def finalize(self, status: str, round_number: int, re_evaluations: int) -> dict[str, Any]:
        """Finalize duration and write summary event to trace."""
        self.usage.investigation_rounds = max(1, round_number)
        self.usage.re_evaluations = re_evaluations
        self.usage.duration_seconds = round(time.monotonic() - self._start, 4)
        usage_dict = self.usage.model_dump()
        self.log_event(
            stage="finalize",
            event_type="investigation_complete",
            status=status,
            usage=usage_dict,
        )
        return usage_dict
