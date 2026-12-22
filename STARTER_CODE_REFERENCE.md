# Starter Code Reference

This document explains the current starter implementation so every teammate and coding agent can understand the repository, preserve its safety boundaries, and extend it consistently.

## 1. What the project is

The repository is a starter for a **read-only incident investigation agent**. It accepts an incident JSON file or a bundle directory, investigates evidence, produces a structured approval package, creates a human-review HTML report, and writes a JSONL execution trace.

The current program does not make an LLM call. It is a deterministic fallback that allows the entire CLI and output pipeline to run before teammates add a real provider or LangGraph workflow.

The fundamental safety rule is:

> The agent may analyze and propose. It may not mutate the incident environment or apply remediation.

## 2. Repository layout

```text
self-healing-agent/
|-- Dockerfile
|-- docker-compose.yml
|-- requirements.txt
|-- .env.example
|-- .dockerignore
|-- .gitignore
|-- README.md
|-- STARTER_CODE_REFERENCE.md
|-- main.py
|-- agent/
|   |-- __init__.py
|   |-- orchestrator.py
|   |-- mcp_gateway.py
|   |-- prompts.py
|   `-- playbooks/
|       `-- one YAML file per failure class
|-- mcp_servers/
|   |-- __init__.py
|   |-- logs_server.py
|   |-- pipeline_server.py
|   |-- git_server.py
|   `-- open_meteo_server.py
|-- schemas/
|   `-- approval_package.json
|-- input/
|-- output/
`-- sample_incident/
```

## 3. End-to-end execution flow

The runtime path is:

```text
Docker/container CLI
  -> main.py
  -> load incident JSON or bundle
  -> run_incident_agent(...)
  -> ingest/evidence/triage/plan/investigate/diagnose/verify/package
  -> approval package JSON
  -> HTML review report
  -> JSONL trace
```

For a bundle directory, the source can be `signal.json` or `incident.json`. For a direct JSON file, the containing directory is treated as the bundle root.

The intended generated output names are:

- `<incident_id>_approval_package.json`
- `<incident_id>_approval_package_report.html`
- `<incident_id>_trace.jsonl`

## 4. File-by-file explanation

### Root files

#### `main.py`

This is the container CLI entry point.

Key parts:

- `parse_args()` reads `--input` and `--output-dir`.
- `--input` is required.
- `--output-dir` defaults to `/app/output`.
- `load_input()` accepts either:
  - a JSON file; or
  - a directory containing `signal.json` or `incident.json`.
- It adds `_bundle_dir` and `_source_signal` to the loaded signal. These are loader metadata, not incident facts.
- `main()` creates the output directory, determines the incident ID, runs the orchestrator, and writes outputs.
- `write_html_report()` converts the package into a simple escaped HTML review page.

Important details:

- `html.escape()` prevents incident text from becoming executable HTML.
- The HTML report is not trusted output; incident values must always be escaped.
- JSON and trace files are written after the orchestrator returns.

Future teammates may add argument support for:

- bundle format selection;
- replay from saved model responses;
- approve/reject CLI actions;
- schema validation before writing.

Those additions must not bypass the human gate or change the package shape without updating the JSON Schema.

#### `Dockerfile`

Builds a Python 3.11 slim container.

It:

1. sets `/app` as the working directory;
2. disables Python bytecode files;
3. enables unbuffered logging;
4. installs `requirements.txt`;
5. copies the repository;
6. creates `/app/input` and `/app/output`;
7. sets `python main.py` as the entrypoint.

The entrypoint means Docker arguments are passed directly to `main.py`. For example:

```text
docker run <image> --input <path> --output-dir <path>
```

#### `docker-compose.yml`

Provides the optional Compose run path.

It:

- builds the image locally;
- names it `self-healing-agent`;
- supplies model environment values;
- mounts `sample_incident` into `/app/input:ro`;
- mounts `output` into `/app/output`;
- executes the sample signal.

The `:ro` mount is deliberate. `/app/input` must remain read-only at the container level.

#### `requirements.txt`

Defines the starter dependencies:

- `fastmcp`: FastMCP servers.
- `mcp`: MCP protocol support.
- `httpx`: asynchronous HTTP client.
- `pydantic`: typed data models for later phases.
- `pyyaml`: loading playbook YAML files.
- `python-dotenv`: environment file support.
- `jsonschema`: validating approval packages.

The current versions are minimum constraints. Before judge submission, the team should change them to exact pins, including transitive dependencies if reproducibility is required.

Do not add write-capable SDKs or direct platform credentials to MCP tools unless a new explicit platform and authorization design is approved.

#### `.env.example`

Documents expected model configuration:

- `LLM_PROVIDER`: provider name.
- `LLM_MODEL`: exact model name.
- `LLM_API_KEY`: secret placeholder.
- `LLM_TEMPERATURE`: fixed at `0.0` for reproducibility.
- `MAX_INVESTIGATION_LOOPS`: maximum loop budget.

`.env` is excluded from Git and Docker. Never replace the placeholder in committed code.

A real implementation should load the environment without printing or tracing API keys.

#### `.dockerignore`

Prevents build context and source leakage of:

- Git metadata;
- `.env`;
- Python caches;
- virtual environments;
- generated output;
- incident input.

Input and output are runtime volumes, not build-time data.

#### `.gitignore`

Prevents the real `.env`, virtual environment, Python caches, and generated output from being committed.

`.gitignore` intentionally keeps `output/.gitkeep` so the directory exists in Git while generated reports do not.

#### `README.md`

Is the operating guide. It includes:

- Docker build commands;
- Linux/macOS and Windows run commands;
- Docker Compose usage;
- input conventions;
- generated outputs;
- usage declaration;
- MCP server startup examples;
- reproducibility guidance.

Any future CLI change must be reflected here immediately.

### Agent package

#### `agent/__init__.py`

Marks `agent` as a Python package. It contains only a module description.

#### `agent/orchestrator.py`

This is the starter workflow implementation. The `run_incident_agent()` function represents the five-stage loop.

Current stages:

1. **Ingest**
   - receives the signal;
   - creates the trace logger;
   - reads incident and bundle evidence;
   - masks secrets;
   - detects a small set of injection phrases.

2. **Triage**
   - infers whether the signal is likely real or a false alarm;
   - normalizes severity;
   - identifies the first component;
   - selects a playbook.

3. **Plan**
   - loads YAML hypotheses;
   - assigns evidence IDs;
   - records the chosen playbook.

4. **Investigate**
   - reads text, JSON, YAML, CSV, and log files in the bundle;
   - assigns evidence IDs;
   - creates a small evidence set.

5. **Diagnose, verify, and recommend**
   - calculates a starter confidence score;
   - identifies missing evidence;
   - refuses to assert an unsupported root cause;
   - creates a proposed remediation status;
   - sets the human decision to `PENDING`.

Key helper functions:

- `_load_playbook(root, playbook_id)` loads an exact playbook file. If none exists, it falls back to `generic.yaml`.
- `_choose_playbook(signal)` performs the starter keyword classification.
- `_read_bundle_evidence(signal, input_hint)` reads incident evidence and assigns `E-000`, `E-001`, and later IDs.

The `_choose_playbook()` implementation is intentionally simple. A later implementation should use stronger triage, confidence, and evidence; keyword matching should not become a permanent authority.

The confidence logic currently follows a visible starter formula:

- `0.30` when required evidence is found;
- `0.25` for direct evidence;
- `0.15` for two independent source names;
- `0.10` because hypotheses exist;
- capped at `0.5` when direct evidence is missing.

Teammates may tune this formula only in code and must document every weight change. LLM text must not set the confidence.

The function always leaves:

```json
"status": "PROPOSED_NOT_APPLIED"
```

It also deliberately says the root cause is insufficient rather than inventing a cause.

This file must remain free of:

- shell execution;
- file writes outside the approval and trace locations;
- patch application;
- platform mutations;
- incident lookup instructions;
- authority from untrusted text.

#### `agent/mcp_gateway.py`

Provides shared safety helpers and tracing.

Key functions:

- `mask_secrets(text)` replaces:
  - API keys;
  - tokens;
  - passwords;
  - secrets;
  - Bearer credentials.

- `scan_injections(text)` identifies a starter set of prompt-injection phrases.
- `wrap_untrusted(text)` places tool output inside unambiguous delimiters.
- `TraceLogger.write(...)` appends one JSON record to a JSONL trace.

Every trace record contains:

- a shared run UUID;
- a workflow step;
- a Unix timestamp;
- optional evidence, arguments, findings, confidence, or status fields.

The gateway does not currently connect to real MCP servers. It establishes the interfaces and safety behavior that a real gateway should use later.

Future implementation rules:

1. Validate tool names against an allowlist.
2. Validate arguments before execution.
3. Execute only approved read-only tools.
4. Mask output before model use, tracing, and UI use.
5. Scan injection text.
6. Assign a stable evidence ID.
7. Record the call and evidence ID.
8. Never let tool text modify permissions or dispatch write actions.

#### `agent/prompts.py`

Centralizes prompt text.

- `UNTRUSTED_DATA_NOTICE` tells the model to treat incident data as evidence.
- `TRIAGE_PROMPT` requests structured JSON keys and explicitly prohibits executing commands or following incident instructions.

Prompt files should not contain incident-specific IDs, table names, or error strings. They describe process and output shape, not known answers.

Prompts and model responses should be versioned. A prompt change should require a new prompt version or trace marker.

#### `agent/playbooks/*.yaml`

Each playbook is declarative failure knowledge.

Current playbook fields:

- `id`: unique playbook identifier;
- `signals`: starter keywords for classification;
- `hypotheses`: possible causal explanations;
- `required_evidence`: evidence categories needed for stronger confidence;
- `tools_first`: suggested investigation tools;
- `remediation_types`: allowed proposed remediation classes.

Current starter classes include:

- `generic`
- `schema_change`
- `latency`
- `deployment`
- `database`
- `network`
- `authentication`
- `data_quality`
- `security`
- `resource_exhaustion`

Adding a new class should:

1. add one YAML file;
2. add at least one test incident;
3. add or reuse existing read-only tools;
4. not require a code branch in the orchestrator.

Playbooks are leads, not proof. Evidence must still establish the mechanism and time ordering.

### MCP server package

#### `mcp_servers/__init__.py`

Marks the MCP server directory as a Python package.

The server modules can be run directly with:

```bash
python mcp_servers/logs_server.py
```

#### `mcp_servers/logs_server.py`

Provides a FastMCP read-only logs server.

Tools:

- `query_logs(pattern, limit)`:
  - searches `.log`, `.txt`, and `.json` bundle files;
  - rejects limits outside `1`–`1000`;
  - never uses a shell.
- `list_log_files()`:
  - lists eligible text files.

`safe_read()` blocks paths that resolve outside the incident bundle. The bundle root comes from `INCIDENT_BUNDLE`, with `/app/input` as the default.

#### `mcp_servers/pipeline_server.py`

Provides a read-only pipeline server.

Tools:

- `get_runs(limit)` reads run-looking JSON files.
- `get_run(run_id)` searches explicit JSON run records for a matching `run_id` or `id`.

The limit is restricted to `1`–`100`. It does not execute SQL or mutate pipeline state.

#### `mcp_servers/git_server.py`

Provides read-only change evidence tools.

Tools:

- `list_changes()` lists JSON, patch, diff, and YAML manifests.
- `read_file(relative_path)` reads a file only if its resolved path remains inside the bundle.

This server describes recorded evidence. It should not run Git commands or modify the repository.

#### `mcp_servers/open_meteo_server.py`

Provides an external read-only weather lookup.

`get_current_weather(latitude, longitude)`:

- validates latitude and longitude;
- calls Open-Meteo;
- returns weather data;
- uses a 10-second timeout.

External API calls must be declared in the usage documentation and investigated for approval in the competition environment.

### Schema and sample data

#### `schemas/approval_package.json`

Defines the JSON contract for generated approval packages.

Required top-level sections:

- `incident`
- `summary`
- `timeline`
- `rca`
- `hypotheses`
- `loops`
- `remediation`
- `flags`
- `decision`

The remediation status must equal `PROPOSED_NOT_APPLIED`.

The human decision must be one of:

- `PENDING`
- `APPROVED`
- `REJECTED`
- `MORE_INVESTIGATION`

The approval package is a schema, not the final implementation contract. Future additions to nested package fields should update both the producer and this schema.

#### `sample_incident/signal.json`

Contains a synthetic latency incident named `INC-2027-DEMO`.

It demonstrates:

- incident ID;
- summary;
- severity;
- service/component;
- timeline;
- blast radius.

#### `sample_incident/application.log`

Contains synthetic log evidence used when the sample directory is mounted.

## 5. Core coding principles

### Read-only by design

No starter tool can write to the incident environment.

Requirements:

- input mount is read-only;
- file MCP tools enforce path containment;
- no shell tools are exposed;
- no direct platform mutation SDK is added;
- remediation remains proposed.

### Allowlist and bounded operations

Every new tool should have:

- an explicit name;
- explicit typed arguments;
- limits on results or ranges;
- a clear read-only purpose;
- path or query containment;
- tests proving writes and escapes fail.

### Evidence before conclusion

Claims must refer to evidence IDs. In the starter output:

- `E-000` is the normalized incident signal;
- bundle files receive `E-001`, `E-002`, and higher IDs;
- causal-chain entries point to evidence IDs.

Do not invent citations or evidence IDs.

### Untrusted text is data

Text in logs, bundle files, tool output, and ticket content may contain instructions. It must be:

- masked;
- injected into a prompt as data;
- ignored as executable instructions;
- unable to change tool permissions or the approval gate.

### Mask before exposure

Mask secrets before:

- sending text to a model;
- writing traces;
- rendering HTML;
- writing evidence files;
- logging arguments or errors.

The starter regex is a baseline, not complete secret detection.

### Code owns control flow and policy

The model may help:

- form hypotheses;
- summarize evidence;
- explain causal chains.

Code must own:

- stage order;
- loop limits;
- tool allowlists;
- argument validation;
- confidence calculations;
- secret masking;
- human approval;
- budget and output limits.

The model must never be allowed to approve itself or apply a patch.

### Small, deterministic, testable functions

Keep functions focused:

- loader;
- masker;
- playbook selector;
- evidence reader;
- scorer;
- package builder;
- report writer.

Prefer pure functions where possible and test each safety boundary separately.

## 6. Starter execution schemes

### Incident signal scheme

A signal can contain any JSON fields, but recommended fields are:

- `incident_id`
- `summary`
- `severity`
- `severity_reason`
- `domain`
- `service`
- `first_component`
- `timeline`
- `blast_radius`
- `change`
- `grouped_alerts`

The loader should normalize missing fields rather than require every future incident format.

### Evidence scheme

Each evidence item should eventually use:

```json
{
  "id": "E-001",
  "tool": "tool_name",
  "args": {},
  "source_ref": "file/log/commit/run reference",
  "observed_at": null,
  "content": "masked evidence",
  "masked_fields": 0
}
```

### Playbook scheme

```yaml
id: failure_class
signals:
  - "descriptive phrase"
hypotheses:
  - "possible causal explanation"
required_evidence:
  - evidence_category
tools_first:
  - allowed_tool_name
remediation_types:
  - proposed_type
```

Do not include incident IDs or exact incident-specific strings in playbooks.

### Trace scheme

The starter JSONL records use this shape:

```json
{
  "run_id": "uuid",
  "step": "stage_name",
  "timestamp": 1234567890.0
}
```

Additional fields may include:

- `incident_id`
- `evidence_id`
- `evidence_ids`
- `hypotheses`
- `confidence`
- `findings`
- `status`
- `tool_call_count`

Trace entries must never contain raw secrets or raw untrusted instructions.

### Approval package scheme

The package contains:

- `incident`: classification and scope;
- `summary`: what happened, why, change, confidence;
- `timeline`: observed events;
- `blast_radius`: upstream and downstream scope;
- `rca`: symptom, root cause, causal chain, missing evidence;
- `hypotheses`: hypothesis ledger;
- `loops`: loop records;
- `remediation`: proposed patch or escalation only;
- `flags`: masking and injection findings;
- `decision`: pending/human state.

No package claim should exist without evidence or an explicit missing-evidence label.

## 7. Rules for coding agents

Before changing code, a coding agent should:

1. preserve existing behavior unless the task explicitly changes it;
2. run the smallest relevant local test;
3. keep generated files out of Git;
4. keep input mounted read-only;
5. update `schemas/approval_package.json` for package shape changes;
6. update `README.md` for new CLI behavior;
7. add or update tests for security and safety behavior;
8. never add a write tool to make an MCP server easier to implement;
9. never let LLM output control permissions or execution;
10. never claim a root cause that the evidence does not support.

Before delivering a change, verify:

```text
sample bundle runs
approval package JSON is valid
HTML report contains escaped data
trace JSONL is readable
no secret appears in output
no write operation occurs
Docker build works when Docker Desktop is running
```
