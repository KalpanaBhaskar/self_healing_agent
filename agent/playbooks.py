"""Dynamic YAML playbook loader and symptom/indicator matcher."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from agent.config import DEFAULT_PLAYBOOKS_DIR


class PossibleCause(BaseModel):
    id: str
    statement: str
    required_evidence: list[str] = Field(default_factory=list)
    optional_evidence: list[str] = Field(default_factory=list)


class Playbook(BaseModel):
    """Structured representation of a failure-class investigation playbook."""

    failure_class: str
    display_name: str
    domain: str
    description: str = ""
    default_severity_hint: str = "medium"
    symptoms: list[str] = Field(default_factory=list)
    indicators: dict[str, list[str]] = Field(default_factory=dict)
    possible_causes: list[PossibleCause] = Field(default_factory=list)
    required_evidence: list[str] = Field(default_factory=list)
    optional_evidence: list[str] = Field(default_factory=list)
    investigation_steps: list[str] = Field(default_factory=list)
    supporting_conditions: list[str] = Field(default_factory=list)
    rejection_conditions: list[str] = Field(default_factory=list)
    missing_evidence_impact: dict[str, str] = Field(default_factory=dict)
    notes: str = ""


class PlaybookRegistry:
    """Loads every *.yaml playbook dynamically so new classes need zero code changes."""

    def __init__(self, playbooks_dir: str | Path = DEFAULT_PLAYBOOKS_DIR) -> None:
        self.playbooks_dir = Path(playbooks_dir)
        self._playbooks: dict[str, Playbook] = {}
        self.reload()

    def reload(self) -> None:
        self._playbooks.clear()
        if not self.playbooks_dir.exists():
            raise FileNotFoundError(f"Playbooks directory not found: {self.playbooks_dir}")
        for path in sorted(self.playbooks_dir.glob("*.yaml")):
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                continue
            pb = Playbook.model_validate(raw)
            self._playbooks[pb.failure_class] = pb

    @property
    def playbooks(self) -> dict[str, Playbook]:
        return dict(self._playbooks)

    def list_classes(self) -> list[str]:
        return sorted(self._playbooks.keys())

    def get(self, failure_class: str) -> Playbook:
        if failure_class in self._playbooks:
            return self._playbooks[failure_class]
        if "generic_fallback" in self._playbooks:
            return self._playbooks["generic_fallback"]
        raise KeyError(f"Playbook '{failure_class}' not found and no generic_fallback exists.")

    def summary_text(self) -> str:
        lines = []
        for name in sorted(self._playbooks.keys()):
            pb = self._playbooks[name]
            lines.append(f"- {pb.failure_class}: {pb.display_name} (domain={pb.domain})")
        return "\n".join(lines)

    def match_best(
        self,
        signal_text: str,
        evidence_text: str = "",
        explicit_hint: str | None = None,
    ) -> tuple[Playbook, float, str, list[str]]:
        """Score playbooks against observed symptoms and evidence keywords.

        Returns (selected_playbook, match_score, reasoning, alternative_classes).
        Falls back to `generic_fallback` when no specialized class matches meaningfully.
        """
        combined = f"{signal_text}\n{evidence_text}".lower()
        signal_low = signal_text.lower()

        if explicit_hint and explicit_hint in self._playbooks and explicit_hint != "generic_fallback":
            pb = self._playbooks[explicit_hint]
            return (
                pb,
                1.0,
                f"Matched explicit failure class '{explicit_hint}' from classification result.",
                [k for k in sorted(self._playbooks) if k not in {explicit_hint, "generic_fallback"}][:3],
            )

        scored: list[tuple[float, str, list[str]]] = []
        for name, pb in self._playbooks.items():
            if name == "generic_fallback":
                continue
            score = 0.0
            hits: list[str] = []

            # Symptom matches contribute modest weight (symptoms can overlap across classes).
            for sym in pb.symptoms:
                sym_l = sym.lower()
                if sym_l in signal_low:
                    score += 1.0
                    hits.append(f"symptom:{sym}")

            # Evidence/log keyword indicators carry stronger diagnostic weight.
            # Use word-boundary matching for alphanumeric keywords so e.g. "401" never matches "R401".
            ev_low = evidence_text.lower()
            for kw in pb.indicators.get("keywords", []):
                kw_l = kw.lower().strip()
                if not kw_l:
                    continue
                if kw_l[0].isalnum() and kw_l[-1].isalnum():
                    pat = re.compile(rf"(?<![a-z0-9_]){re.escape(kw_l)}(?![a-z0-9_])")
                    in_ev = bool(pat.search(ev_low))
                    in_sig = bool(pat.search(signal_low))
                else:
                    in_ev = kw_l in ev_low
                    in_sig = kw_l in signal_low
                if in_ev:
                    score += 3.0
                    hits.append(f"indicator:{kw}")
                elif in_sig:
                    score += 2.0
                    hits.append(f"signal_indicator:{kw}")

            if score > 0:
                scored.append((score, name, hits))

        scored.sort(key=lambda item: (-item[0], item[1]))
        # Require at least one concrete indicator match (score >= 2.0) to pick a specialized playbook;
        # otherwise use generic_fallback for unseen/ambiguous failure classes.
        if not scored or scored[0][0] < 2.0:
            fb = self.get("generic_fallback")
            reason = (
                "No specialized playbook had strong symptom/indicator evidence; "
                "selected generic_fallback strategy for unbiased hypothesis-driven investigation."
            )
            alts = [item[1] for item in scored[:3]]
            return fb, 0.0, reason, alts

        top_score, top_name, top_hits = scored[0]
        pb = self._playbooks[top_name]
        alts = [item[1] for item in scored[1:4]]
        reason = (
            f"Selected playbook '{top_name}' (score={top_score:.1f}) based on matched "
            f"indicators: {', '.join(top_hits[:6])}."
        )
        return pb, top_score, reason, alts

    def to_dict(self, failure_class: str) -> dict[str, Any]:
        return self.get(failure_class).model_dump()
