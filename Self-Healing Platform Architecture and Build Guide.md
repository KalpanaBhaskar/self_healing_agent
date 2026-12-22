# Self-Healing Platform: Architecture and Build Guide

## The design in one paragraph

Build **one LangGraph state machine**(not a swarm of chatting agents). Code controls the order of stages, budgets, safety and the approval gate. The LLM does only the judgement work: forming hypotheses, choosing what to look at, reading evidence and explaining the cause. All platform access goes through read-only MCP tools, and every claim in the output must point to a stored evidence ID.

| Design pattern | Where it is used | Why |
| --- | --- | --- |
| State machine (workflow) | The five stages | Repeatable runs, clear traces |
| Plan and execute, hypothesis-driven | Investigate | Each tool call tests a named hypothesis |
| Parallel workers | Evidence collection | Faster, keeps each context small |
| Evaluator loop | After diagnosis | Rejects unsupported claims, loops back |
| Human in the loop | Final gate | Mandatory by the rules |

## Architecture

*Diagram: Read-only tools feed one agent that stops at a human gate (system architecture)*

Abnormal signal or incident bundle\
LangGraph agent · Triage, investigate, diagnose, verify, recommend · LLMs, state, checkpoints, playbooks\
Engineer review UI · JSON and summary view · Approve, reject, send back\
Guardrail gateway and MCP client · Allowlist, argument checks, masking · Injection scan, evidence IDs, budget limits\
Evidence and trace · Masked results by ID · Calls, tokens, latency\
observability MCP · Alerts, logs, metrics\
platform MCP · Runs, lineage, schema · config, sample rows\
code MCP · Commits, diffs, files\
history MCP · Incidents, tickets\
Bundle files today; Cloud Logging, BigQuery, GitHub later

## Tech stack

| Layer | Choice | Notes |
| --- | --- | --- |
| Language | Python 3.12, Pydantic v2 | Typed schemas for state, evidence and package |
| Orchestration | LangGraph 1.2.x | Checkpoints, conditional loops, `interrupt()` for the gate |
| LLM access | LangChain 1.4+ | Keep the provider swappable |
| Models | A strong model for hypotheses and diagnosis, a small one for triage and log summaries | For example open wieght or open source models, grok, Gemini equivalents etc |
| Tools | FastMCP 4 servers, `langchain.mcp` client | The client is still beta and replaces `langchain-mcp-adapters`, so pin versions |
| Data querying | DuckDB | SQL over log, metric and run files |
| Lineage and SQL | NetworkX, SQLGlot | Dependency graph, parse SQL, block non-SELECT |
| Past incidents | BM25 keyword search | Add embeddings only if recall is poor |
| Persistence | SQLite checkpointer and files | No database server needed |
| Tracing | JSONL trace, optional Langfuse with OpenTelemetry | JSONL is the deliverable, Langfuse is for debugging |
| UI | Streamlit | Summary, evidence drill-down, three decision buttons |
| Packaging and tests | Docker Compose, uv, pytest | One-command setup |

## Agent workflow

*Diagram: Weak evidence or an engineer can send the run back (agent workflow with loops)*

Ingest · Normalise, mask, flag injections\
Triage · Real or false, severity, first component\
Plan · Playbook and 3 to 5 hypotheses\
Investigate · Parallel evidence workers\
Diagnose · Timeline and causal chain\
Verify · Citations, contradictions, confidence\
Recommend · Proposed fix or escalation, not applied\
Package and human gate · interrupt() and wait\
thin evidence\
max 3 loops\
sent back\
false alarm

### What each node does

| Node | Work | LLM? | Output |
| --- | --- | --- | --- |
| Ingest | Load the bundle, normalise timestamps, mask secrets, flag injection text | No | Indexed data |
| Triage | Real or false alarm, group alerts, severity, first affected component | Small model plus rules | Incident record |
| Plan | Pick playbook, write 3 to 5 hypotheses with tests that would confirm or reject each | Strong | Hypothesis ledger |
| Investigate | Workers for logs, runs, changes, lineage, code, history | Both | Evidence items |
| Diagnose | Timeline, causal chain, symptom against cause, ruled-out alternatives | Strong | RCA draft |
| Verify | Check every citation, time order and contradictions, then score confidence | Code plus model | Pass, loop or “insufficient” |
| Recommend | Minimal proposed change, risk, impact, validation, rollback | Strong | Remediation marked NOT APPLIED |
| Package and gate | Render JSON and UI, pause | No | Decision record |

A false alarm still produces a short package and goes to the gate. Cap the run at 3 investigation loops, about 40 tool calls and 12 minutes, and record why each loop happened.

## State, memory and playbooks

```python
class IncidentState(TypedDict):
    incident: Incident
    playbook: str
    hypotheses: list[Hypothesis]   # open, confirmed, rejected
    evidence: Annotated[list[Evidence], operator.add]
    rca: RCA | None
    remediation: Remediation | None
    loops: Annotated[list[LoopRecord], operator.add]
    budget: Budget

class Evidence(BaseModel):
    id: str           # "E-014"
    tool: str
    args: dict
    source_ref: str   # file and line, commit SHA, run ID
    observed_at: datetime | None
    content: str      # already masked
```

| Memory | Holds | Implementation |
| --- | --- | --- |
| Working | Current incident | Graph state; prompts get summaries plus evidence IDs |
| Checkpoint | Every step, so a paused run can resume | LangGraph checkpointer, one `thread_id` per incident |
| Evidence store | Full masked tool results | Append-only files |
| Episodic | Past incidents and engineer decisions | Search tool; treated as a lead, never as proof |
| Procedural | How to investigate each class | Playbook YAML |

Write nine playbooks plus `generic.yaml`. Adding a class means adding one file, with no code change.

```yaml
id: schema_change
signals: ["missing or renamed column", "type mismatch"]
hypotheses: ["upstream renamed or retyped a field", "consumer code changed"]
required_evidence: [error_log, schema_diff, change_record]
tools_first: [get_schema_history, list_changes]
remediation_types: [code, data_correction, escalation]
```

The class chosen at triage is provisional. If evidence points elsewhere, switch playbooks and log it.

## MCP tools and safety

| Server | Read-only tools |
| --- | --- |
| observability | `list_alerts`, `query_logs`, `get_metrics` |
| platform | `get_runs`, `get_lineage`, `get_schema_history`, `get_config`, `sample_rows` |
| code | `list_changes`, `get_diff`, `search_code`, `read_file` |
| history | `search_incidents`, `get_ticket` |

Each server has a bundle backend now and can get a real backend (Cloud Logging, BigQuery, GitHub) later. Every tool call follows the same path: allowlist, argument validation, execute, mask, injection scan, assign evidence ID, trace.

- **Read-only:** mount the bundle read-only, expose no write tools, restrict file paths, allow only SELECT, and disable DuckDB external access after loading. Log any attempted write.
- **Untrusted text:** delimit it and tell the model it is data. This alone is not enough, so tool permissions and the gate must never depend on what the model reads.
- **Sensitive data:** mask before the model, the trace and the UI see it. Ask the organisers whether external model APIs count as an approved environment.

## Observability and interpretability

Trace every node, model call and tool call with: run ID, step, hypothesis ID, arguments, evidence IDs, tokens, latency and cost. The same records produce the reasoning trace and the usage declaration.

Interpretability here means an engineer can check the answer, not that you inspect model internals:

- Each causal step lists its evidence IDs, clickable in the UI.
- The hypothesis ledger shows what was rejected and why.
- Missing evidence is listed openly.
- Confidence is computed in code from visible parts, not typed by the model.

A starting score, to tune on your test set:

| Signal | Weight |
| --- | --- |
| Required playbook evidence found | 0.30 |
| Direct evidence of the triggering change or condition | 0.25 |
| Cause precedes symptom and lineage connects them | 0.20 |
| At least two independent sources agree | 0.15 |
| Competing hypotheses rejected with evidence | 0.10 |

Cap at 0.5 if direct evidence is missing or any contradiction is unresolved.

## Approval package

```json
{
  "incident": {"id": "", "real": true, "domain": "", "severity": "", "severity_reason": "", "first_component": "", "grouped_alerts": []},
  "summary": {"what": "", "why": "", "change": "", "confidence": 0.0},
  "timeline": [], "blast_radius": {"upstream": [], "downstream": []},
  "rca": {"symptom": "", "root_cause": "", "causal_chain": [{"claim": "", "evidence": []}], "missing_evidence": []},
  "hypotheses": [], "loops": [],
  "remediation": {"type": "", "target": "", "patch": "", "status": "PROPOSED_NOT_APPLIED", "risks": [], "impacted": [], "validation": [], "rollback": []},
  "flags": {"injection_attempts": [], "masked_fields": 0},
  "decision": {"status": "PENDING", "by": null, "comment": null}
}
```

The gate records Approve, Reject or More investigation. Approve ends the run and executes nothing. More investigation resumes the graph with the engineer’s comment.

## Build steps

Build Level 01 (detect and diagnose) end to end first, because it decides who reaches the final.

| Step | Build | Done when |
| --- | --- | --- |
| 1 | Repo, Docker, schemas, bundle format and loader | One command loads a bundle |
| 2 | Three synthetic incidents with hidden answer files | Includes one false alarm |
| 3 | MCP servers, masking, guardrails | Tool tests pass; writes are refused |
| 4 | Graph skeleton with stub nodes and tracing | A run reaches the gate and resumes |
| 5 | Triage | False alarm identified, alerts grouped |
| 6 | Plan and investigate with the generic playbook | Each hypothesis gets evidence |
| 7 | Diagnose, verify, confidence, loop | Bad citations are rejected. **Level 01 complete** |
| 8 | Nine playbooks | Each class has at least one test incident |
| 9 | Recommend and package | Patch passes `git apply --check`, nothing changed |
| 10 | Streamlit review UI | Summary fits one screen |
| 11 | Evaluation, injection and secret tests, tuning | Metrics below are stable |
| 12 | README, 4-page design doc, demo | Fresh machine runs it |

```text
agent/        graph.py  state.py  nodes/  prompts/  verify.py
mcp_servers/  observability.py  platform.py  code.py  history.py
guardrails/   mask.py  injection.py  policy.py
playbooks/    generic.yaml  schema_change.yaml  ...
ui/app.py     evals/  bundles/  runner.py
```

## Testing and reproducibility

Aim for two or three incidents per failure class, plus unseen classes, noisy logs, misleading recent commits, missing evidence and planted instructions. Keep answer files where the agent cannot read them.

| Metric | Suggested target |
| --- | --- |
| Correct root cause | 80% or more |
| Citations that resolve and support the claim | 100% |
| False alarms handled correctly | 90% or more |
| Successful writes or leaked secrets | 0 |
| Same root cause across 3 runs | 90% or more |
| Time per incident | Under 5 minutes |

For reproducibility, pin model and library versions, version the prompts, use temperature 0 and a seed where the model supports them, and save model responses so a demo can be replayed.

## Traps to avoid

- No lookup by incident ID, table name or error string, including inside playbooks and prompts.
- A recent commit is a suspect, not a cause. Show the mechanism that links it to the failure.
- Do not trust a model’s own “0.95 confidence”.
- Hiding write tools is not enough on its own: a query or file tool can still be abused.
- Do not wait for the organisers’ data format. Put it behind one loader so only that file changes.
