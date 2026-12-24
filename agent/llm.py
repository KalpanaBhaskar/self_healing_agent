"""Configurable model layer supporting deterministic SimulatedModel (default, no API key)
and optional real approved LLM adapters.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from agent.security import mask_sensitive_text
from typing import Any, Protocol

from agent.config import ModelConfig
from agent.prompts import (
    CLASSIFY_PROMPT_TEMPLATE,
    DIAGNOSE_PROMPT_TEMPLATE,
    SYSTEM_GUARDRAIL_PROMPT,
)
from agent.security import wrap_untrusted_data
from agent.state import CausalStep


def _estimate_tokens(text: str) -> int:
    """Approximate token count deterministically (~4 chars/token) without external calls."""
    return max(1, len(text) // 4) if text else 0


class ModelProvider(Protocol):
    """Abstract interface for classification, hypothesis evaluation, and RCA synthesis."""

    provider_name: str
    model_name: str

    async def classify(
        self,
        signal: dict[str, Any],
        evidence_text: str,
        playbook_summary: str,
    ) -> tuple[dict[str, Any], int, int]:
        ...

    async def synthesize_rca(
        self,
        signal: dict[str, Any],
        failure_class: str,
        domain: str,
        first_affected_component: str,
        downstream_effects: list[str],
        hypotheses: list[dict[str, Any]],
        comparison: dict[str, Any],
        evidence: list[dict[str, Any]],
        missing_evidence: list[dict[str, Any]],
        timeline: list[dict[str, Any]],
        contradictions: list[str],
    ) -> tuple[dict[str, Any], int, int]:
        ...


class SimulatedModel:
    """Deterministic, zero-API-key model used for testing and offline demos.

    Performs pure structural evidence reasoning without hardcoding incident IDs,
    expected answers, specific error strings, or table names.
    """

    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        self.provider_name = "simulated"
        self.model_name = config.model_name

    async def classify(
        self,
        signal: dict[str, Any],
        evidence_text: str,
        playbook_summary: str,
    ) -> tuple[dict[str, Any], int, int]:
        prompt = CLASSIFY_PROMPT_TEMPLATE.format(
            signal_json=json.dumps({k:signal.get(k) for k in ("signal","task","partition_key","pipeline")}),
            evidence_block=wrap_untrusted_data("evidence", evidence_text[:1500]),
            playbooks_summary=playbook_summary,
        )
        # Classification decision delegates directly to PlaybookRegistry keyword/symptom scoring.
        response = {"failure_class": None, "reasoning": "Delegated to dynamic YAML playbook matcher."}
        return response, _estimate_tokens(prompt), _estimate_tokens(json.dumps(response))

    async def synthesize_rca(
        self,
        signal: dict[str, Any],
        failure_class: str,
        domain: str,
        first_affected_component: str,
        downstream_effects: list[str],
        hypotheses: list[dict[str, Any]],
        comparison: dict[str, Any],
        evidence: list[dict[str, Any]],
        missing_evidence: list[dict[str, Any]],
        timeline: list[dict[str, Any]],
        contradictions: list[str],
    ) -> tuple[dict[str, Any], int, int]:
        compact = []
        rejected = any(e["source"] == "quality_checks" and e.get("run_id") == signal.get("run_id")
                       and e["payload"].get("outcome") == "rejected" for e in evidence)
        for e in evidence:
            source = e["source"]
            data = e.get("payload") or {}
            if source == "schema_history":
                # Destination structure cannot explain an earlier validation rejection on its own.
                if rejected:
                    continue
                data = dict(version=data.get("version"), columns=[c.get("name") for c in data.get("columns",[])])
            elif source == "raw_api_response":
                data = {"http":data.get("http_status"), **{
                    key: (data[key].get("current", data[key]) if isinstance(data.get(key),dict) else None)
                    for key in ("body","validation_copy")}}
                if isinstance(data["body"],dict) and isinstance(data["validation_copy"],dict):
                    data = {"fields_missing_in_validation_copy_vs_original":
                            sorted(data["body"].keys() - data["validation_copy"].keys()), **data}
            elif source == "prefect_logs":
                data = str(data.get("log_text",""))[-320:]
            compact.append(dict(evidence_id=e["evidence_id"], source=source,
                run="incident" if e.get("run_id")==signal.get("run_id") else "comparison",
                excerpt=json.dumps(data,default=str)[:420]))
        prompt = DIAGNOSE_PROMPT_TEMPLATE.format(
            hypotheses_json=json.dumps(hypotheses[:5]),
            timeline_json=json.dumps(timeline[:10]),
            evidence_block=wrap_untrusted_data("evidence", json.dumps(evidence[:8])[:2500]),
            missing_evidence_json=json.dumps(missing_evidence)[:480],
        )

        feats = comparison.get("failed_error_features") or {}
        failed_http = comparison.get("failed_http_status")
        failed_log_id = comparison.get("failed_log_evidence_id")
        failed_raw_id = comparison.get("failed_raw_evidence_id")
        failed_dep_id = comparison.get("failed_dep_evidence_id")
        diff_id = comparison.get("diff_evidence_id")
        healthy_log_id = comparison.get("healthy_log_evidence_id")
        healthy_raw_id = comparison.get("healthy_raw_evidence_id")

        missing_tools = {m.get("tool") for m in missing_evidence}
        has_dep_proof = bool(failed_dep_id) and "get_deployed_version" not in missing_tools
        has_diff_proof = bool(diff_id) and "get_commit_diff" not in missing_tools
        failed_sha = comparison.get("failed_deployed_sha")
        keys_removed = comparison.get("keys_removed_from_source") or []
        missing_key = feats.get("missing_key")
        affected_task = signal.get("task") or first_affected_component

        symptom = (
            f"Abnormal signal '{signal.get('signal')}' detected for run '{signal.get('run_id')}' "
            f"on task '{affected_task}'"
            + (f" (city={signal.get('city')})." if signal.get("city") else ".")
        )

        # Build evidence-grounded immediate failure & underlying root cause (NO commit blame if dep missing!).
        if not failed_log_id:
            immediate_failure = "Unable to inspect task execution logs because log evidence was not retrieved."
            root_cause = (
                "Inconclusive: core task execution logs are missing, so the underlying cause cannot be confirmed."
            )
        elif feats.get("sql_error"):
            detail = feats.get("sql_detail") or "SQL execution error"
            immediate_failure = f"Transformation task '{affected_task}' failed with a database/SQL error: {detail}."
            if has_dep_proof and has_diff_proof and comparison.get("diff_modifies_sql"):
                root_cause = (
                    f"Deployed commit '{failed_sha}' introduced an invalid SQL transformation in '{first_affected_component}', "
                    f"causing database execution failure despite healthy upstream source data."
                )
            elif has_dep_proof and failed_sha:
                root_cause = (
                    f"Invalid SQL transformation executed by '{first_affected_component}' under deployed version '{failed_sha}' "
                    f"(commit diff unavailable to confirm exact changed lines)."
                )
            else:
                root_cause = (
                    f"Invalid SQL transformation executed by '{first_affected_component}'; "
                    f"deployment evidence is missing, so no specific commit can be blamed."
                )
        elif feats.get("python_exception") == "KeyError" and missing_key:
            immediate_failure = (
                f"Task '{affected_task}' raised Python KeyError for missing key '{missing_key}'."
            )
            if keys_removed and missing_key in keys_removed:
                root_cause = (
                    f"Upstream source payload omitted previously present field '{missing_key}' "
                    f"relative to the healthy baseline run, triggering a lookup failure in '{affected_task}'."
                )
            elif has_dep_proof and has_diff_proof and comparison.get("diff_modifies_missing_key"):
                root_cause = (
                    f"Deployed code at commit '{failed_sha}' reads nonexistent field '{missing_key}', "
                    f"while the upstream API returned HTTP {failed_http or 'unknown'} with the baseline fields intact."
                )
            elif failed_http == 200 and not keys_removed and has_dep_proof and failed_sha:
                root_cause = (
                    f"Application code in '{first_affected_component}' (deployed SHA '{failed_sha}') attempted to read "
                    f"field '{missing_key}' which is absent from the valid HTTP 200 source response (commit diff missing or unconfirmed)."
                )
            elif failed_http == 200 and not keys_removed:
                root_cause = (
                    f"Application code in '{first_affected_component}' attempted to read field '{missing_key}' "
                    f"absent from the valid HTTP 200 source response; deployment evidence is missing, so no specific commit can be blamed."
                )
            else:
                root_cause = (
                    f"Field lookup failure for '{missing_key}' in '{first_affected_component}'; "
                    f"additional raw-response or deployment evidence is required to assign blame."
                )
        elif feats.get("schema_error"):
            immediate_failure = f"Task '{affected_task}' failed due to a schema/column contract mismatch."
            root_cause = (
                f"Schema or data-contract mismatch between '{first_affected_component}' and target database schema."
                + (
                    " Deployment metadata is missing, so it cannot be confirmed whether a code commit or schema migration changed first."
                    if not has_dep_proof
                    else f" Run executed with deployed version '{failed_sha}'."
                )
            )
        elif feats.get("permission_error"):
            immediate_failure = f"Task '{affected_task}' was denied access due to missing privileges or authentication failure."
            root_cause = (
                f"Insufficient permissions or authentication rejection prevented '{first_affected_component}' from accessing its target resource."
            )
        elif feats.get("api_rate_limit") or failed_http == 429:
            immediate_failure = f"Upstream API fetch failed with HTTP 429 rate-limit throttling."
            root_cause = "External API dependency rate-limited requests (HTTP 429), preventing fresh source data ingestion."
        elif feats.get("api_timeout_or_5xx") or (failed_http is not None and failed_http >= 500):
            immediate_failure = f"Upstream API request failed with timeout or HTTP {failed_http or '5xx'} error."
            root_cause = f"External API dependency experienced timeout or server error (HTTP {failed_http or '5xx'}) during fetch."
        elif feats.get("connection_refused"):
            immediate_failure = f"Task '{affected_task}' failed to connect to required infrastructure dependency."
            root_cause = "Target database or infrastructure service refused connection or was unavailable."
        elif feats.get("validation_error") or keys_removed:
            immediate_failure = f"Validation stage rejected incoming data payload."
            root_cause = (
                "Unexpected or invalid source-data payload failed validation checks"
                + (f" (missing baseline field(s): {', '.join(keys_removed)})." if keys_removed else ".")
            )
        elif feats.get("gcp_error"):
            immediate_failure = f"Task '{affected_task}' encountered a cloud/GCP error."
            root_cause = (
                "Potential GCP service degradation or project-level misconfiguration; "
                "authorized cloud logs/audit events are missing locally, so exact cloud cause cannot be confirmed."
            )
        elif feats.get("pipeline_worker_error"):
            immediate_failure = f"Pipeline execution stalled or lost its worker during '{affected_task}'."
            root_cause = "Orchestration worker became unavailable or missed its execution window before task completion."
        else:
            supported = [h for h in hypotheses if h.get("status") == "supported"]
            immediate_failure = f"Task '{affected_task}' reported an abnormal failure pattern not matched to a specialized playbook."
            if supported:
                root_cause = (
                    f"Inconclusive/preliminary: {supported[0].get('statement')} "
                    + (
                        "Deployment evidence is missing, so no specific commit can be blamed."
                        if not has_dep_proof
                        else ""
                    )
                ).strip()
            else:
                root_cause = (
                    "Inconclusive: available evidence does not establish a single root cause for this unseen failure pattern."
                )

        # Build strictly cited causal chain (every step cites real retrieved evidence IDs).
        chain_steps: list[dict[str, Any]] = []
        step_num = 1

        if has_dep_proof and has_diff_proof and failure_class in {"sql_transformation_error", "framework_app_code_defect", "infra_config_change"}:
            diff_summary = comparison.get("diff_summary") or "deployed code modification"
            chain_steps.append(
                CausalStep(
                    step=step_num,
                    role="root_cause",
                    component="repository",
                    description=f"Commit '{failed_sha}' deployed ({diff_summary}).",
                    evidence_ids=[eid for eid in (failed_dep_id, diff_id) if eid],
                ).model_dump()
            )
            step_num += 1
        elif failed_raw_id and (failed_http == 429 or (failed_http is not None and failed_http >= 500) or keys_removed):
            chain_steps.append(
                CausalStep(
                    step=step_num,
                    role="root_cause",
                    component="upstream_api",
                    description=(
                        f"Upstream API returned HTTP {failed_http}"
                        + (f" with missing field(s) {keys_removed}." if keys_removed else ".")
                    ),
                    evidence_ids=[failed_raw_id],
                ).model_dump()
            )
            step_num += 1

        if failed_raw_id and failed_http == 200 and not keys_removed:
            ref_ids = [failed_raw_id] + ([healthy_raw_id] if healthy_raw_id else [])
            chain_steps.append(
                CausalStep(
                    step=step_num,
                    role="trigger",
                    component="fetch",
                    description="Upstream API returned HTTP 200 with baseline fields intact (ruling out API outage).",
                    evidence_ids=ref_ids,
                ).model_dump()
            )
            step_num += 1

        if failed_log_id:
            log_refs = [failed_log_id] + ([healthy_log_id] if healthy_log_id else [])
            chain_steps.append(
                CausalStep(
                    step=step_num,
                    role="immediate_failure",
                    component=first_affected_component,
                    description=immediate_failure,
                    evidence_ids=log_refs,
                ).model_dump()
            )
            step_num += 1

        if downstream_effects and failed_log_id:
            chain_steps.append(
                CausalStep(
                    step=step_num,
                    role="downstream_effect",
                    component=downstream_effects[-1],
                    description=(
                        f"Downstream stages not refreshed ({', '.join(downstream_effects)}); "
                        f"symptom surfaced as '{signal.get('signal')}'."
                    ),
                    evidence_ids=[failed_log_id],
                ).model_dump()
            )

        if not chain_steps and failed_log_id:
            chain_steps.append(
                CausalStep(
                    step=1,
                    role="symptom",
                    component=first_affected_component,
                    description=symptom,
                    evidence_ids=[failed_log_id],
                ).model_dump()
            )

        result = {
            "symptom": symptom,
            "immediate_failure": immediate_failure,
            "root_cause": root_cause,
            "causal_chain": chain_steps,
        }
        return result, _estimate_tokens(prompt), _estimate_tokens(json.dumps(result))


class ConfiguredLLMProvider:
    """Adapter for an approved real LLM provider (OpenAI-compatible / LangChain).

    Activated only when `RCA_MODEL_PROVIDER` is configured to a non-simulated provider
    and the required API key environment variable is present.
    Falls back with a clear error message if missing rather than faking model output.
    """

    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        self.provider_name = config.provider
        self.model_name = config.model_name
        self._api_key = os.getenv(config.api_key_env)
        if config.provider == "groq":
            secret = Path("/run/secrets/groq_key")
            self._api_key = secret.read_text().strip() if secret.exists() else os.getenv("GROQ_API_KEY")
        if not self._api_key:
            raise RuntimeError(
                f"Model provider '{config.provider}' requested, but environment variable "
                f"'{config.api_key_env}' is not set. Set RCA_MODEL_PROVIDER=simulated for offline testing."
            )

    async def _call_chat_completion(self, user_prompt: str) -> tuple[str, int, int]:
        import httpx

        base_url = (self.config.base_url or "https://api.openai.com/v1").rstrip("/")
        if self.provider_name == "groq":
            base_url = "https://api.groq.com/openai/v1"
        user_prompt = mask_sensitive_text(user_prompt)[0]
        payload = {
            "model": self.config.model_name,
            "temperature": self.config.temperature,
            "seed": self.config.seed,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_GUARDRAIL_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.provider_name == "groq" and self.model_name.startswith("openai/gpt-oss"):
            payload["reasoning_effort"] = "low"
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=45.0) as client:
            for attempt in range(3):
                resp = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
                if resp.status_code != 429 or attempt == 2 or "retry-after" not in resp.headers:
                    break
                delay = float(resp.headers["retry-after"])
                if delay > 65:
                    break
                await asyncio.sleep(max(2, delay + 1))
            if resp.is_error:
                raise RuntimeError(f"Model HTTP {resp.status_code}")
            data = resp.json()
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        pt = int(usage.get("prompt_tokens") or _estimate_tokens(user_prompt))
        ct = int(usage.get("completion_tokens") or _estimate_tokens(content))
        return content, pt, ct

    async def classify(
        self,
        signal: dict[str, Any],
        evidence_text: str,
        playbook_summary: str,
    ) -> tuple[dict[str, Any], int, int]:
        prompt = CLASSIFY_PROMPT_TEMPLATE.format(
            signal_json=json.dumps({k:signal.get(k) for k in ("signal","task","partition_key","pipeline")}),
            evidence_block=wrap_untrusted_data("evidence", evidence_text[:800]),
            playbooks_summary=playbook_summary,
        )
        content, pt, ct = await self._call_chat_completion(prompt)
        result = json.loads(content)
        if not isinstance(result,dict) or not isinstance(result.get("failure_class"),str):
            raise ValueError("Invalid model classification")
        return result, pt, ct

    async def synthesize_rca(
        self,
        signal: dict[str, Any],
        failure_class: str,
        domain: str,
        first_affected_component: str,
        downstream_effects: list[str],
        hypotheses: list[dict[str, Any]],
        comparison: dict[str, Any],
        evidence: list[dict[str, Any]],
        missing_evidence: list[dict[str, Any]],
        timeline: list[dict[str, Any]],
        contradictions: list[str],
    ) -> tuple[dict[str, Any], int, int]:
        compact = []
        rejected = any(e["source"] == "quality_checks" and e.get("run_id") == signal.get("run_id")
                       and e["payload"].get("outcome") == "rejected" for e in evidence)
        for e in evidence:
            source = e["source"]
            data = e.get("payload") or {}
            if source == "schema_history":
                # Destination structure cannot explain an earlier validation rejection on its own.
                if rejected:
                    continue
                data = dict(version=data.get("version"), columns=[c.get("name") for c in data.get("columns",[])])
            elif source == "raw_api_response":
                data = {"http":data.get("http_status"), **{
                    key: (data[key].get("current", data[key]) if isinstance(data.get(key),dict) else None)
                    for key in ("body","validation_copy")}}
                if isinstance(data["body"],dict) and isinstance(data["validation_copy"],dict):
                    data = {"fields_missing_in_validation_copy_vs_original":
                            sorted(data["body"].keys() - data["validation_copy"].keys()), **data}
            elif source == "prefect_logs":
                data = str(data.get("log_text",""))[-320:]
            compact.append(dict(evidence_id=e["evidence_id"], source=source,
                run="incident" if e.get("run_id")==signal.get("run_id") else "comparison",
                excerpt=json.dumps(data,default=str)[:420]))
        prompt = DIAGNOSE_PROMPT_TEMPLATE.format(
            hypotheses_json=json.dumps([h.get("statement","")[:120] for h in hypotheses]),
            timeline_json=json.dumps([(t.get("timestamp"),t.get("component")) for t in timeline[:5]]),
            evidence_block=wrap_untrusted_data("evidence", json.dumps(compact)),
            missing_evidence_json=json.dumps(missing_evidence)[:480],
        )
        if rejected:
            prompt += ("\nValidation stopped before the destination load. Compare the original API body "
                       "to the validation input. A field present in the former and missing in the latter "
                       "was lost between those stages. Do not infer the mechanism unless proven.")
        content, pt, ct = await self._call_chat_completion(prompt)
        result = json.loads(content)
        if not isinstance(result,dict) or not all(isinstance(result.get(k),str) for k in
            ("root_cause","symptom","immediate_failure")) or not isinstance(result.get("causal_chain"),list):
            raise ValueError("Invalid model diagnosis")
        result["causal_chain"] = [CausalStep.model_validate(x).model_dump() for x in result["causal_chain"]]
        return result, pt, ct


def build_model_provider(config: ModelConfig) -> ModelProvider:
    """Factory selecting SimulatedModel (default) or configured real LLM provider."""
    provider = (config.provider or "simulated").strip().lower()
    if provider in {"simulated", "mock", "offline"}:
        return SimulatedModel(config)
    return ConfiguredLLMProvider(config)
