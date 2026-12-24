# Evidence backends

`agent.mcp_gateway.call_tool(name, args)` routes the five read-only evidence
tools through this adapter layer. Set `EVIDENCE_BACKEND=auto` (default) to use
a saved run bundle when it contains the requested run or SHA pair, otherwise
use live Prefect/PostgreSQL. Set it to `bundle` or `live` to force one backend.

Live mode uses `PREFECT_API_URL` (default `http://prefect:4200/api`) and the
read-only PostgreSQL account configured by `PLATFORM_HOST` (default Docker
service `postgres`), `PLATFORM_PORT` (default `5432`), `PLATFORM_DATABASE`,
`PLATFORM_READER_USER` (default `evidence_reader`), and `PLATFORM_READER`.
Keep the caller on a Docker network shared with the `postgres` and `prefect`
services. If `EVIDENCE_DATABASE_URL` is set, it must use the `evidence_reader`
role; it takes precedence over the individual PostgreSQL settings. Install
`adapters/requirements.txt` for PostgreSQL support. `INCIDENT_BUNDLE` selects
the root of saved incident bundles, and `GIT_REPOSITORY` selects the local Git
checkout used for committed diffs.

The gateway allowlists `get_task_logs`, `get_api_request_history`,
`get_raw_response`, `get_deployed_version`, and `get_commit_diff`. It validates each argument set,
masks returned secrets, and marks all returned payloads as untrusted while
listing detected instruction-like phrases. Write-like tool requests are
rejected and recorded through the existing `TraceLogger` at
`TOOL_DENIAL_TRACE_PATH` (default `output/tool_denials.jsonl`).
