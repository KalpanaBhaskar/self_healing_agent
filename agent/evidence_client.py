"""Replaceable asynchronous evidence client with read-only guardrails and local stand-in."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from agent.config import ALLOWED_READ_ONLY_TOOLS
from agent.security import (
    ReadOnlyViolationError,
    mask_sensitive_data,
    scan_payload_for_injection,
    validate_read_only_tool,
)
from agent.state import EvidenceRecord, SecurityFlag, ToolResult, utc_now_iso
from agent.tracing import TraceLogger


class EvidenceClientProtocol(Protocol):
    """Shared replaceable interface per Team_Work_Split.pdf p.6."""

    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        ...


class GuardedEvidenceClient:
    """Wraps any EvidenceClient (local stand-in or Person 2 MCP gateway) with:
    - strict read-only allowlist enforcement
    - bounded tool-call budget enforcement
    - secret/PII masking before evidence enters agent state or LLM context
    - prompt-injection scanning & flagging
    - JSONL trace logging
    """

    def __init__(
        self,
        backend: EvidenceClientProtocol | Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
        trace_logger: TraceLogger | None = None,
        allowed_tools: frozenset[str] = ALLOWED_READ_ONLY_TOOLS,
        max_tool_calls: int = 40,
    ) -> None:
        self._backend = backend
        self.trace_logger = trace_logger
        self.allowed_tools = allowed_tools
        self.max_tool_calls = max_tool_calls
        self.tool_call_count = 0
        self.denied_count = 0
        self.security_flags: list[SecurityFlag] = []
        self._seen_flag_keys: set[tuple[str, str | None, str]] = set()
        self._evidence_counter = 0

    def _add_flag(self, flag: SecurityFlag) -> None:
        key = (flag.flag_type, flag.evidence_id, flag.description)
        if key not in self._seen_flag_keys:
            self._seen_flag_keys.add(key)
            self.security_flags.append(flag)
            if self.trace_logger:
                self.trace_logger.log_event(
                    stage="security",
                    event_type=flag.flag_type,
                    severity=flag.severity,
                    evidence_id=flag.evidence_id,
                    source=flag.source,
                    description=flag.description,
                    matched_excerpt=flag.matched_excerpt,
                )

    def _next_evidence_id(self) -> str:
        self._evidence_counter += 1
        return f"E{self._evidence_counter:02d}"

    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Execute a read-only evidence tool call and return normalized ToolResult dict."""
        allowed, deny_reason = validate_read_only_tool(name, self.allowed_tools)
        if not allowed:
            self.denied_count += 1
            if self.trace_logger:
                self.trace_logger.record_tool_call(
                    stage="collect_evidence",
                    tool_name=name,
                    args=args,
                    records_count=0,
                    evidence_ids=[],
                    denied=True,
                    deny_reason=deny_reason,
                )
            self._add_flag(
                SecurityFlag(
                    flag_type="read_only_denied",
                    severity="high",
                    source=name,
                    description=deny_reason or f"Denied non-read-only tool call: {name}",
                )
            )
            raise ReadOnlyViolationError(deny_reason or f"Tool '{name}' is not permitted.")

        if self.tool_call_count >= self.max_tool_calls:
            reason = f"Tool-call budget exhausted ({self.max_tool_calls} max calls)."
            if self.trace_logger:
                self.trace_logger.log_event(
                    stage="collect_evidence",
                    event_type="budget_limit_reached",
                    tool_name=name,
                    reason=reason,
                )
            return ToolResult(records=[], missing_reason=reason).model_dump()

        self.tool_call_count += 1
        if callable(self._backend) and not hasattr(self._backend, "call_tool"):
            raw_result = await self._backend(name, args)
        else:
            raw_result = await self._backend.call_tool(name, args)  # type: ignore[union-attr]

        raw_records = list(raw_result.get("records") or []) if isinstance(raw_result, dict) else []
        missing_reason = raw_result.get("missing_reason") if isinstance(raw_result, dict) else None

        normalized_records: list[EvidenceRecord] = []
        evidence_ids: list[str] = []

        for item in raw_records:
            if not isinstance(item, dict):
                continue
            ev_id = str(item.get("evidence_id") or self._next_evidence_id())
            source = str(item.get("source") or name)
            run_id = str(item.get("run_id") or args.get("run_id") or "unknown")
            observed_at = str(item.get("observed_at") or utc_now_iso())
            locator = str(item.get("locator") or f"{source}/{run_id}")
            raw_payload = item.get("payload")
            if not isinstance(raw_payload, dict):
                raw_payload = {"value": raw_payload}

            # Mask secrets/PII before entering state or model context.
            masked_payload, redacted_hits = mask_sensitive_data(raw_payload)
            if redacted_hits:
                self._add_flag(
                    SecurityFlag(
                        flag_type="secret_redacted",
                        severity="medium",
                        evidence_id=ev_id,
                        source=source,
                        description=f"Masked sensitive fields/patterns: {', '.join(redacted_hits)}.",
                    )
                )

            # Scan untrusted payloads for prompt-injection attempts.
            for inj_flag in scan_payload_for_injection(masked_payload, evidence_id=ev_id, source=source):
                self._add_flag(inj_flag)

            rec = EvidenceRecord(
                evidence_id=ev_id,
                source=source,
                run_id=run_id,
                observed_at=observed_at,
                locator=locator,
                payload=masked_payload,
            )
            normalized_records.append(rec)
            evidence_ids.append(ev_id)

        if self.trace_logger:
            self.trace_logger.record_tool_call(
                stage="collect_evidence",
                tool_name=name,
                args=args,
                records_count=len(normalized_records),
                evidence_ids=evidence_ids,
                missing_reason=missing_reason,
            )

        return ToolResult(records=normalized_records, missing_reason=missing_reason).model_dump()


class LocalEvidenceClient:
    """Local stand-in implementing Team_Work_Split.pdf p.6 evidence contracts.

    Supports two fixture shapes cleanly:
    1. Run-folder layout (Team_Work_Split.pdf p.6):
       `<root>/runs/<run_id>/run.json`, `raw.json`, `task.log`, optional `diffs/<base>__<deployed>.json`
    2. In-memory dictionary store (great for unit tests and replay variations).

    Never fabricates missing evidence: returns empty `records` with a clear `missing_reason`.
    """

    def __init__(
        self,
        bundle_dir: str | Path | None = None,
        store: dict[str, Any] | None = None,
    ) -> None:
        self.bundle_dir = Path(bundle_dir) if bundle_dir else None
        self.store: dict[str, Any] = store or {}
        self._counter = 0

    def _ev_id(self, prefix: str = "E") -> str:
        self._counter += 1
        return f"{prefix}{self._counter:02d}"

    def _read_json(self, path: Path) -> dict[str, Any] | None:
        if self.bundle_dir and not path.resolve().is_relative_to(self.bundle_dir.resolve()):
            return None
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {"value": data}
        except (OSError, json.JSONDecodeError):
            return None

    def _run_dir(self, run_id: str) -> Path | None:
        if not self.bundle_dir:
            return None
        root = self.bundle_dir.resolve()
        if not run_id or "/" in run_id or chr(92) in run_id or run_id in (".",".."):
            return None
        meta = self._read_json(root / "run.json") or {}
        if meta.get("run_id") == run_id:
            return root
        candidate = self.bundle_dir / "runs" / run_id
        if candidate.is_dir() and candidate.resolve().is_relative_to(root):
            return candidate
        direct = self.bundle_dir / run_id
        if direct.is_dir() and direct.resolve().is_relative_to(root):
            return direct
        return None

    def _get_run_meta(self, run_id: str) -> dict[str, Any] | None:
        runs_map = self.store.get("runs") or {}
        if run_id in runs_map:
            return runs_map[run_id].get("run_meta") or runs_map[run_id]
        run_dir = self._run_dir(run_id)
        if run_dir:
            return self._read_json(run_dir / "run.json")
        return None

    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Dispatch the four essential Person 3 evidence tools (plus optional baseline lookup)."""
        if name == "get_task_logs":
            return self._get_task_logs(
                run_id=str(args.get("run_id", "")),
                task=args.get("task"),
            )
        if name == "get_raw_response":
            return self._get_raw_response(
                run_id=str(args.get("run_id", "")),
                city=args.get("city"),
            )
        if name == "get_deployed_version":
            return self._get_deployed_version(run_id=str(args.get("run_id", "")))
        if name == "get_commit_diff":
            return self._get_commit_diff(
                base_sha=args.get("base_sha"),
                deployed_sha=args.get("deployed_sha"),
            )
        if name == "get_pipeline_runs":
            return self._get_pipeline_runs(limit=int(args.get("limit", 10)))
        return ToolResult(
            records=[],
            missing_reason=f"LocalEvidenceClient stand-in does not have data source for tool '{name}'.",
        ).model_dump()

    def _get_task_logs(self, run_id: str, task: str | None) -> dict[str, Any]:
        if not run_id:
            return ToolResult(records=[], missing_reason="Missing required argument 'run_id'.").model_dump()

        # Check in-memory store first.
        run_entry = (self.store.get("runs") or {}).get(run_id)
        if run_entry is not None:
            logs = run_entry.get("task_logs")
            if logs is None:
                return ToolResult(
                    records=[],
                    missing_reason=f"No task log recorded for run_id='{run_id}' task='{task}'.",
                ).model_dump()
            meta = run_entry.get("run_meta") or {}
            observed_at = str(run_entry.get("log_timestamp") or meta.get("timestamp") or utc_now_iso())
            payload = dict(logs) if isinstance(logs, dict) else {"log_text": str(logs)}
            payload.setdefault("task", task or meta.get("task"))
            payload.setdefault("status", meta.get("status"))
            return ToolResult(
                records=[
                    EvidenceRecord(
                        evidence_id=self._ev_id(),
                        source="prefect_logs",
                        run_id=run_id,
                        observed_at=observed_at,
                        locator=f"runs/{run_id}/task.log",
                        payload=payload,
                    )
                ],
                missing_reason=None,
            ).model_dump()

        # Check filesystem bundle directory.
        run_dir = self._run_dir(run_id)
        if run_dir:
            log_path = run_dir / "task.log"
            meta = self._read_json(run_dir / "run.json") or {}
            if not log_path.is_file() or not log_path.resolve().is_relative_to(run_dir.resolve()):
                return ToolResult(
                    records=[],
                    missing_reason=f"task.log not found for run_id='{run_id}'.",
                ).model_dump()
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
            return ToolResult(
                records=[
                    EvidenceRecord(
                        evidence_id=self._ev_id(),
                        source="prefect_logs",
                        run_id=run_id,
                        observed_at=str(meta.get("timestamp") or utc_now_iso()),
                        locator=f"runs/{run_id}/task.log",
                        payload={
                            "task": task or meta.get("task"),
                            "status": meta.get("status"),
                            "log_text": log_text,
                            "duration_seconds": meta.get("duration_seconds"),
                            "rows_loaded": meta.get("rows_loaded"),
                            "retries": meta.get("retries", 0),
                        },
                    )
                ],
                missing_reason=None,
            ).model_dump()

        return ToolResult(
            records=[],
            missing_reason=f"Run '{run_id}' not found in local evidence source.",
        ).model_dump()

    def _get_raw_response(self, run_id: str, city: str | None) -> dict[str, Any]:
        if not run_id:
            return ToolResult(records=[], missing_reason="Missing required argument 'run_id'.").model_dump()

        run_entry = (self.store.get("runs") or {}).get(run_id)
        if run_entry is not None:
            raw = run_entry.get("raw_response")
            if raw is None:
                return ToolResult(
                    records=[],
                    missing_reason=f"No raw API response recorded for run_id='{run_id}' city='{city}'.",
                ).model_dump()
            meta = run_entry.get("run_meta") or {}
            observed_at = str(run_entry.get("raw_timestamp") or meta.get("timestamp") or utc_now_iso())
            payload = dict(raw) if isinstance(raw, dict) else {"body": raw}
            payload.setdefault("city", city or meta.get("city"))
            return ToolResult(
                records=[
                    EvidenceRecord(
                        evidence_id=self._ev_id(),
                        source="raw_api_response",
                        run_id=run_id,
                        observed_at=observed_at,
                        locator=f"runs/{run_id}/raw.json",
                        payload=payload,
                    )
                ],
                missing_reason=None,
            ).model_dump()

        run_dir = self._run_dir(run_id)
        if run_dir:
            raw_path = run_dir / "raw.json"
            meta = self._read_json(run_dir / "run.json") or {}
            raw_data = self._read_json(raw_path)
            if raw_data is None:
                return ToolResult(
                    records=[],
                    missing_reason=f"raw.json not found for run_id='{run_id}'.",
                ).model_dump()
            raw_data.setdefault("city", city or meta.get("city"))
            return ToolResult(
                records=[
                    EvidenceRecord(
                        evidence_id=self._ev_id(),
                        source="raw_api_response",
                        run_id=run_id,
                        observed_at=str(raw_data.get("fetched_at") or meta.get("timestamp") or utc_now_iso()),
                        locator=f"runs/{run_id}/raw.json",
                        payload=raw_data,
                    )
                ],
                missing_reason=None,
            ).model_dump()

        return ToolResult(
            records=[],
            missing_reason=f"Raw API response unavailable for run_id='{run_id}'.",
        ).model_dump()

    def _get_deployed_version(self, run_id: str) -> dict[str, Any]:
        if not run_id:
            return ToolResult(records=[], missing_reason="Missing required argument 'run_id'.").model_dump()

        run_entry = (self.store.get("runs") or {}).get(run_id)
        if run_entry is not None:
            dep = run_entry.get("deployed_version")
            if dep is None:
                meta = run_entry.get("run_meta") or {}
                if meta.get("deployed_sha"):
                    dep = {
                        "deployed_sha": meta.get("deployed_sha"),
                        "base_sha": meta.get("base_sha"),
                        "deployed_at": meta.get("deployed_at") or meta.get("timestamp"),
                        "config_version": meta.get("config_version"),
                    }
            if not dep or not dep.get("deployed_sha"):
                return ToolResult(
                    records=[],
                    missing_reason=f"Deployment version metadata missing for run_id='{run_id}'.",
                ).model_dump()
            observed_at = str(dep.get("deployed_at") or (run_entry.get("run_meta") or {}).get("timestamp") or utc_now_iso())
            return ToolResult(
                records=[
                    EvidenceRecord(
                        evidence_id=self._ev_id(),
                        source="deployment_metadata",
                        run_id=run_id,
                        observed_at=observed_at,
                        locator=f"runs/{run_id}/run.json#deployed_sha",
                        payload=dict(dep),
                    )
                ],
                missing_reason=None,
            ).model_dump()

        meta = self._get_run_meta(run_id)
        if meta and meta.get("deployed_sha"):
            return ToolResult(
                records=[
                    EvidenceRecord(
                        evidence_id=self._ev_id(),
                        source="deployment_metadata",
                        run_id=run_id,
                        observed_at=str(meta.get("deployed_at") or meta.get("timestamp") or utc_now_iso()),
                        locator=f"runs/{run_id}/run.json#deployed_sha",
                        payload={
                            "deployed_sha": meta.get("deployed_sha"),
                            "base_sha": meta.get("base_sha"),
                            "deployed_at": meta.get("deployed_at") or meta.get("timestamp"),
                            "config_version": meta.get("config_version"),
                        },
                    )
                ],
                missing_reason=None,
            ).model_dump()

        return ToolResult(
            records=[],
            missing_reason=f"Deployment version metadata is missing for run_id='{run_id}'.",
        ).model_dump()

    def _get_commit_diff(self, base_sha: str | None, deployed_sha: str | None) -> dict[str, Any]:
        if not base_sha or not deployed_sha:
            return ToolResult(
                records=[],
                missing_reason="Both 'base_sha' and 'deployed_sha' are required to retrieve commit diff.",
            ).model_dump()
        if base_sha == deployed_sha:
            return ToolResult(
                records=[],
                missing_reason=f"No commit change between identical SHAs ({base_sha} == {deployed_sha}).",
            ).model_dump()

        diff_key = f"{base_sha}..{deployed_sha}"
        diffs_map = self.store.get("commit_diffs") or {}
        diff_entry = diffs_map.get(diff_key)
        if diff_entry is not None:
            payload = dict(diff_entry)
            payload.setdefault("base_sha", base_sha)
            payload.setdefault("deployed_sha", deployed_sha)
            return ToolResult(
                records=[
                    EvidenceRecord(
                        evidence_id=self._ev_id(),
                        source="git_diff",
                        run_id=str(payload.get("run_id") or deployed_sha),
                        observed_at=str(payload.get("committed_at") or utc_now_iso()),
                        locator=f"git://diff/{base_sha}..{deployed_sha}",
                        payload=payload,
                    )
                ],
                missing_reason=None,
            ).model_dump()

        if self.bundle_dir:
            diff_file = self.bundle_dir / "commit_diffs.json"
            all_diffs = self._read_json(diff_file) or {}
            if diff_key in all_diffs and isinstance(all_diffs[diff_key], dict):
                payload = dict(all_diffs[diff_key])
                payload.setdefault("base_sha", base_sha)
                payload.setdefault("deployed_sha", deployed_sha)
                return ToolResult(
                    records=[
                        EvidenceRecord(
                            evidence_id=self._ev_id(),
                            source="git_diff",
                            run_id=str(payload.get("run_id") or deployed_sha),
                            observed_at=str(payload.get("committed_at") or utc_now_iso()),
                            locator=f"git://diff/{base_sha}..{deployed_sha}",
                            payload=payload,
                        )
                    ],
                    missing_reason=None,
                ).model_dump()

        return ToolResult(
            records=[],
            missing_reason=f"Commit diff unavailable for '{base_sha}..{deployed_sha}'.",
        ).model_dump()

    def _get_pipeline_runs(self, limit: int = 10) -> dict[str, Any]:
        records: list[EvidenceRecord] = []
        runs_map = self.store.get("runs") or {}
        if runs_map:
            for run_id, entry in list(runs_map.items())[:limit]:
                meta = entry.get("run_meta") or {}
                records.append(
                    EvidenceRecord(
                        evidence_id=self._ev_id(),
                        source="pipeline_runs",
                        run_id=run_id,
                        observed_at=str(meta.get("timestamp") or utc_now_iso()),
                        locator=f"runs/{run_id}/run.json",
                        payload={
                            "run_id": run_id,
                            "task": meta.get("task"),
                            "city": meta.get("city"),
                            "status": meta.get("status"),
                            "timestamp": meta.get("timestamp"),
                            "deployed_sha": meta.get("deployed_sha"),
                            "base_sha": meta.get("base_sha"),
                        },
                    )
                )
        elif self.bundle_dir:
            runs_dir = self.bundle_dir / "runs"
            if runs_dir.exists():
                for child in sorted(runs_dir.iterdir())[:limit]:
                    meta = self._read_json(child / "run.json")
                    if not meta:
                        continue
                    rid = str(meta.get("run_id") or child.name)
                    records.append(
                        EvidenceRecord(
                            evidence_id=self._ev_id(),
                            source="pipeline_runs",
                            run_id=rid,
                            observed_at=str(meta.get("timestamp") or utc_now_iso()),
                            locator=f"runs/{rid}/run.json",
                            payload=meta,
                        )
                    )
        if not records:
            return ToolResult(records=[], missing_reason="No pipeline run history available.").model_dump()
        return ToolResult(records=records, missing_reason=None).model_dump()
