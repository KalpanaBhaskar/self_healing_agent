# Self-Healing Incident Intelligence Agent

This repository provides a Dockerized, read-only incident investigation agent for the SHAASTRA 2027 Hackathon.
It produces a JSON approval package, an HTML review report, and a JSONL trace. It never applies remediation.

## Prerequisites

- Docker Desktop or Docker Engine
- Optional: copy `.env.example` to `.env` and configure an LLM provider

## One-command setup and run

```bash
docker build -t self-healing-agent .

# Linux/macOS
docker run --rm \
  --env-file .env \
  -v "$(pwd)/sample_incident:/app/input:ro" \
  -v "$(pwd)/output:/app/output" \
  self-healing-agent --input /app/input/signal.json --output-dir /app/output

# Windows PowerShell
docker run --rm `
  --env-file .env `
  -v "${PWD}\sample_incident:/app/input:ro" `
  -v "${PWD}\output:/app/output" `
  self-healing-agent --input /app/input/signal.json --output-dir /app/output
```

On Windows, copy `.env.example` to `.env` before using `--env-file`.

Or run the included Docker Compose bundle:

```bash
docker compose up --build
```

## Usage

Provide either a signal JSON file or a bundle directory:

```bash
docker run --rm \
  --env-file .env \
  -v "$(pwd)/sample_incident:/app/input:ro" \
  -v "$(pwd)/output:/app/output" \
  self-healing-agent --input /app/input/signal.json --output-dir /app/output
```

When `--input` is a directory, the loader expects `signal.json` or `incident.json` and includes text and JSON evidence files from the directory.

Outputs use `<incident_id>_approval_package.json`, `<incident_id>_approval_package_report.html`, and `<incident_id>_trace.jsonl`.

## Usage Declaration

The agent:

- performs read-only evidence investigation only;
- masks API keys, passwords, tokens, secrets, and Bearer credentials;
- treats all incident text and MCP tool output as untrusted data;
- records model-independent and tool-independent steps in a JSONL trace;
- requires a human decision before any remediation;
- never executes generated patches or write operations.

Approve, Reject, and More Investigation decisions are represented by the package gate. Running the container does not apply a change.

## Reproducibility

Set `LLM_TEMPERATURE=0.0`, pin the model in `.env`, and preserve the emitted trace. Library versions are pinned in `requirements.txt` through minimum constraints. The current fallback investigation is deterministic without an API key.

## MCP servers

Run a server over stdio, for example:

```bash
python mcp_servers/logs_server.py
```

The four servers are `logs_server.py`, `pipeline_server.py`, `git_server.py`, and `open_meteo_server.py`. They expose read-only or explicitly bounded tools.
