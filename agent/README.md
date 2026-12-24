# Person 03 – AI Investigation and Diagnosis (`agent/`)

Level 1 Root Cause Analysis (RCA) agent for the **SHAASTRA 2027 Self-Healing Platform** hackathon (`codex/rca`).

> **Scope:** Level 1 (**Observe → Detect → Diagnose**). This agent is **read-only**, never applies patches/fixes, and ends every investigation at the human review gate (`applied: false`, `approval_status: "pending_review"`).

---

## Architecture Overview

The module implements a genuine stateful **LangGraph** workflow (`agent/graph.py`) with **SQLite checkpoint persistence** (`AsyncSqliteSaver`), **SQLite FTS5/BM25 historical memory** (`agent/memory.py`), **YAML failure-class playbooks** (`agent/playbooks/`), a **replaceable async evidence client** (`agent/evidence_client.py`), **security guardrails** (`agent/security.py`), and **JSONL tracing** (`agent/tracing.py`).

```text
START
  └─> triage (validate signal, group alerts, check false alarm, SLA severity)
        ├─ [false_alarm] ──> generate_report ──> END
        └─ [real_incident] ─> classify (playbook matcher + configurable model)
                                └─> select_playbook (YAML playbook or generic_fallback)
                                      └─> generate_hypotheses (3–5 competing + FTS5 history)
                                            └─> plan_investigation <──────┐
                                                  └─> collect_evidence    │ (bounded loop:
                                                        └─> test_hypotheses  commit diff /
                                                              └─> reconstruct_timeline  healthy baseline)
                                                                    └─> diagnose <──┐
                                                                          └─> verify │ (bounded re-eval:
                                                                                ├─ [investigate_more] ──┘  citations /
                                                                                ├─ [re_evaluate] ───────┘  commit blame)
                                                                                └─ [finalize / inconclusive]
                                                                                      └─> generate_report ──> END
```

---

## Module Structure (Person 3 Ownership Only)

| File | Responsibility |
|---|---|
| `agent/config.py` | Budgets (`max_rounds=3`, `max_tool_calls=40`, `wall_clock_seconds=720`), SLA targets, dependency topology, read-only tool allowlist, model config |
| `agent/state.py` | Pydantic models (`EvidenceRecord`, `ToolResult`, `RCAPackage`, etc.) and `InvestigationState` TypedDict |
| `agent/security.py` | Read-only tool allowlist, secret/PII masking, prompt-injection detection & untrusted-data framing |
| `agent/tracing.py` | `TraceLogger` writing one JSON event per line (JSONL) with usage, tokens, tool calls, loops, and confidence |
| `agent/memory.py` | SQLite agent memory (incidents, hypotheses, evidence index, reports) + FTS5/BM25 historical search |
| `agent/playbooks.py` | Dynamic YAML playbook loader (`PlaybookRegistry`) and symptom/indicator scoring |
| `agent/playbooks/*.yaml` | 9 problem-statement failure classes + `generic_fallback.yaml` |
| `agent/evidence_client.py` | Replaceable `async call_tool(name, args)` contract, `GuardedEvidenceClient`, and `LocalEvidenceClient` stand-in |
| `agent/analysis.py` | Alert grouping, SLA severity, NetworkX blast-radius/first-affected component, failed-vs-healthy comparison, timeline, contradiction detection, heuristic confidence scoring |
| `agent/llm.py` | `SimulatedModel` (default, zero API key) and `ConfiguredLLMProvider` (OpenAI-compatible) |
| `agent/prompts.py` | Reproducible prompt templates (`rca-prompts-v1.0`) with untrusted-data delimiters |
| `agent/graph.py` | LangGraph `StateGraph` with 11 nodes and conditional routing |
| `agent/orchestrator.py` | Shared entry point `async run_incident_agent(signal, trace_path)` + local CLI |
| `agent/requirements-person3.txt` | Person 3 module dependencies (separate from root `requirements.txt`) |
| `tests/agent/` | Automated pytest suite & isolated fixtures (never imported by production code) |

---

## Shared Integration Contracts (`Team_Work_Split.pdf` p. 6)

### Entry Point
```python
from agent.orchestrator import run_incident_agent

package = await run_incident_agent(
    signal=alert_dict,                # accepts alert_id or incident_id
    trace_path="reports/INC001.jsonl",
    evidence_client=mcp_gateway,      # Person 2's async call_tool(name, args) backend or callable
)
```

### Evidence Client Contract
`async call_tool(name, args) -> {"records": [...], "missing_reason": str | None}`

Required tools:
- `get_task_logs(run_id, task)`
- `get_raw_response(run_id, city)`
- `get_deployed_version(run_id)`
- `get_commit_diff(base_sha, deployed_sha)`

Each record contains: `evidence_id`, `source`, `run_id`, `observed_at`, `locator`, `payload`.

### Output Package
Returns a dictionary preserving both `Team_Work_Split.pdf` p. 6 (`evidence`, `rca.causal_chain` with cited `evidence_id`s) and `Open_Meteo_Level1_Clear_Build_Guide.pdf` p. 16 fields (`incident_id`, `status`, `severity`, `domain`, `first_affected_component`, `root_cause`, `causal_chain`, `confidence`, `evidence_ids`, `impact`, `rejected_hypotheses`, `missing_evidence`, `trace_ref`), plus `applied: false`, `level: "level_1"`, `timeline`, `contradictions`, `security_flags`, `usage`, and `severity_justification`.

---

## Adding a New Failure Class (No Code Changes Required)

Create a new YAML file in `agent/playbooks/<class_name>.yaml` containing:
- `failure_class`, `display_name`, `domain`, `description`
- `symptoms`, `indicators.keywords`
- `possible_causes` (with `id`, `statement`, `required_evidence`, `optional_evidence`)
- `required_evidence`, `optional_evidence`
- `investigation_steps`, `supporting_conditions`, `rejection_conditions`
- `missing_evidence_impact`

`PlaybookRegistry` automatically loads every `*.yaml` file at startup.

---

## Configuring a Real Approved Model

By default, the agent runs offline using `SimulatedModel` (deterministic, no API key required):
```powershell
$env:RCA_MODEL_PROVIDER = "simulated"
```

To connect an approved OpenAI-compatible LLM later:
```powershell
$env:RCA_MODEL_PROVIDER = "openai_compatible"
$env:RCA_MODEL_NAME = "<approved-model-name>"
$env:RCA_MODEL_BASE_URL = "<approved-endpoint-url>"
$env:RCA_MODEL_API_KEY_ENV = "OPENAI_API_KEY"
$env:OPENAI_API_KEY = "<key>"
```

---

## Running Locally

### Run all automated tests
```powershell
python -m pytest tests/agent -v
```

### Run CLI against a local alert + run-folder bundle
```powershell
python -m agent.orchestrator --signal path\to\alert.json --bundle-dir path\to\bundle --trace reports\A001.jsonl
```

---

## Confidence Heuristic & Honest Uncertainty

Aligned with `Open_Meteo_Level1_Clear_Build_Guide.pdf` p. 14 (**not** a calibrated probability):
- Required evidence: `30%`
- Direct causal evidence: `25%`
- Timeline & baseline dependencies: `20%`
- Independent source agreement: `15%`
- Rejected alternatives: `10%`

Hard caps are enforced when:
- Task logs are missing (`≤ 0.35`, `inconclusive`)
- Unresolved contradictions remain (`≤ 0.55`, `uncertain`)
- Raw response missing for field-lookup/API/data-quality diagnosis (`≤ 0.60`)
- Deployment metadata missing for code/SQL/config attribution (`≤ 0.62`, commit blame blocked)
- GCP cloud logs unavailable locally (`≤ 0.60`, `uncertain`)
- Unseen failure class using `generic_fallback` (`≤ 0.65`, `inconclusive`)

---

## Known Limitations

- `SimulatedModel` performs deterministic structural reasoning for offline verification; nuanced natural-language synthesis over ambiguous unseen logs improves once an approved LLM is connected.
- Authorized GCP cloud evidence (`get_service_incidents`, `get_cloud_logs`, `get_audit_events`, `get_bigquery_jobs`) is not available locally; GCP incidents explicitly report this evidence gap and cap confidence.
- Local tests use `LocalEvidenceClient` stand-ins until integration with Person 2's live FastMCP gateway.
