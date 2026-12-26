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

## Level 2 / Task 1A: read-only source connector

Run these from the checkout root in PowerShell with Python 3.10+ and Git installed.

~~~powershell
.\Check-Git.ps1                   # compare local main with GitHub main
.\Check-Git.ps1 -Provider local   # offline
.\Check-Git.ps1 -Provider github  # GitHub only
python -B -m unittest discover -s tests -p test_git_repository.py -v
~~~

The check uses the configured branch even if a feature branch is checked out. It compares the branch tip, supported paths and blob IDs, and a sample source file. Differences are reported without pulling, resetting or writing to either repository. The test suite creates temporary throwaway repositories. Docker, PostgreSQL and Groq are unnecessary for this standalone check.

The operator can set process environment variables before running Python. The check does not load .env files.

| Variable | Default |
|---|---|
| REPOSITORY_PROVIDER | local for Repository(), overridden by the check's provider flag |
| GIT_REPOSITORY | current project root |
| REPOSITORY_OWNER | KalpanaBhaskar |
| REPOSITORY_NAME | self_healing_agent |
| REPOSITORY_BRANCH | main |
| REPOSITORY_GITHUB_TOKEN | unset for public repositories. For private repositories use a fine-grained token restricted to read-only contents for the chosen repository. |

In Python, instantiate adapters.git_repository.Repository with local or github. history returns up to 20 commit IDs. files, read, changed_files and diff accept full commit IDs. diff compares a single path present at both revisions. The path inventory omits unsupported extensions, environment files, symlinks and submodules. File reads are UTF-8 and limited to 128 KiB. Large or truncated GitHub trees fail explicitly. The API performs GET requests only and rejects redirects.

Source text is untrusted and may contain embedded credentials. Keep it internal and apply the evidence masking and injection checks before any future model integration. This check prints metadata only. A matching branch tip does not prove which commit ran in Docker. Run attribution and LangGraph tool integration are separate work.
