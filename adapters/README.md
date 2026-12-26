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

## Level 2 / Task 1C - Git evidence inside LangGraph

With Docker Desktop, Python 3.10+, Git and the existing Groq setup, start from the repository root.

~~~powershell
.\Start-Demo.ps1
.\tests\platform\run-lab.ps1 -Case healthy
.\tests\platform\run-lab.ps1 -Case healthy
.\Check-GitTools.ps1
.\Check-GitTools.ps1 -EnvironmentName live
~~~

Two registered executions with an earlier successful load are needed per environment. The standalone check uses the latest eligible run, queries all eight tools through GuardedEvidenceClient and checks restricted requests. It does not generate incidents or call Groq. If runners are already registered, use Start-Demo.ps1 -ReviewOnly to update the reviewer alone.

For an end-to-end exercise, run `.\tests\platform\run-lab.ps1 -Case schema` and select the newest failed Weather Lab run at http://127.0.0.1:8501. This controlled failure consumes Groq quota. Inspect Evidence and Trace. Existing reports are historical and are not automatically regenerated.

| Tool | Evidence |
|---|---|
| get_deployed_version | Verified SHA, image, environment, repository and deployment ID |
| get_last_healthy_version | Prior successful run and SHA for the same dataset, partition, environment and repository |
| get_recent_commits | Up to five commits ending at the deployed version, never a newer branch head |
| get_changed_files | Changed paths within the inspected scope |
| get_commit_diff | Up to six files and 4,000 characters of historical diff with a truncation flag |
| get_config_changes | Scoped Dockerfile, YAML and TOML differences |
| get_file_content | Up to 20 lines and 2,000 characters from deployed or verified baseline source |
| find_symbol | Python definition locations from static parsing without executing the code |

The graph selects tools according to available evidence. Identical SHAs skip the diff. An empty scoped comparison is not evidence of a code regression. Changed source inspection is a first excerpt, not causal attribution. No automatic fixes.

The host exports clean runner revisions plus up to 12 recent checkout commits at demo startup. The reviewer mounts output/git-snapshots read-only without mounting Git credentials or the checkout. Files come from committed local objects, including unpushed revisions. Only selected data_platform Python, Dockerfile, YAML, TOML and database/migrations SQL files are included. File and size limits apply. Protect the ignored local snapshots as source code. The Groq diagnosis prompt excludes raw Git excerpts and patch text. The reviewer treats missing snapshots as missing evidence. To refresh a known available revision use `python -B -m adapters.git_snapshot FULL_40_CHARACTER_SHA` from the host. No deployment is inferred from HEAD.

## Level 2 / Task 1D - correlate runtime errors with deployed code

A Prefect error can contain a long traceback. The live reader extracts a unique innermost application frame before shortening the log. The graph calls get_runtime_location against the deployed snapshot. It verifies the path, line and function using Python syntax trees. The reviewer never executes repository source.

For SQL embedded in a literal execute call, a statement-relative error line can be mapped to a source line when the text and identifier agree. The call site and SQL line can differ. A matching location identifies where a failure surfaced. Database schema history remains the evidence of a rename.

For a Python KeyError, the first supported pattern is a single-line literal dictionary lookup on a function argument. A changed lookup needs a matching exception, verified healthy and deployed revisions, a scoped file change and both HTTP bodies agreeing on the old and missing keys. Ambiguous frames, missing snapshots, dynamic SQL and complex expressions may lack a verified link. Commit attribution is separate.

To inspect a fresh result, run the isolated schema case and open Weather Lab, then Overview and Trace graph. The Code location card appears when cited. Evidence also contains the source excerpt. Older saved reports are preserved.

~~~powershell
.\tests\platform\run-lab.ps1 -Case schema
docker run --rm --network none --entrypoint python -v "${PWD}/tests/test_runtime_source.py:/app/tests/test_runtime_source.py:ro" self-healing-agent -m pytest -q tests/test_runtime_source.py
~~~
