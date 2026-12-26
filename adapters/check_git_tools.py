"""Verify the same guarded Git calls used by the live reviewer without invoking Groq."""
import asyncio
import sys

from adapters.platform import connect, PlatformClient
from agent.evidence_client import GuardedEvidenceClient


async def check(source):
    with connect(source) as db:
        row = db.execute("""SELECT * FROM observability.deployment_history
            WHERE environment=%s AND dataset_id='weather' AND deployed_sha IS NOT NULL
            AND base_sha IS NOT NULL AND finished_at IS NOT NULL
            ORDER BY started_at DESC LIMIT 1""", (source,)).fetchone()
        legacy = db.execute("""SELECT * FROM observability.deployment_history
            WHERE deployment_id IS NULL LIMIT 1""").fetchone()
    if not row:
        sys.exit("Need two registered runs including a healthy baseline. See adapters/README.md.")
    print(source, "run", row["run_id"], "|", row["comparison"])
    client = GuardedEvidenceClient(PlatformClient(source, row))
    rid = row["run_id"]

    async def call(tool, **params):
        result = await client.call_tool(tool, dict(run_id=rid, **params))
        if not result["records"]:
            sys.exit(f"FAIL: {tool}: {result['missing_reason']}")
        record = result["records"][0]
        if record["run_id"] != rid:
            sys.exit("Wrong evidence scope")
        print("PASS", tool, record["evidence_id"])
        return record["payload"]

    dep = await call("get_deployed_version")
    baseline = await call("get_last_healthy_version")
    history = await call("get_recent_commits")
    if not (history["commits"][0] == dep["deployed_sha"] == row["deployed_sha"]
            and baseline["base_sha"] == row["base_sha"]):
        sys.exit("FAIL: Deployment mismatch")
    print("Deployed", dep["deployed_sha"][:10], "previous healthy", baseline["base_sha"][:10])
    changed = await call("get_changed_files")
    diff = await call("get_commit_diff", base_sha=row["base_sha"], deployed_sha=row["deployed_sha"])
    if changed["files"] != diff["files"]:
        sys.exit("FAIL: file inventory mismatch")
    print(diff["summary"])
    await call("get_config_changes")
    symbol = await call("find_symbol", symbol="fetch", path="data_platform/flow.py")
    match = symbol["matches"][0]
    content = await call("get_file_content", path=match["path"], line=match["line"])
    if "def fetch(" not in content["excerpt"]:
        sys.exit("FAIL: missing function at reported line")
    print("Verified fetch() in", match["path"], "line", match["line"])
    for tool, params in [("get_file_content", {"path":"data_platform/.env"}),
                         ("get_commit_diff", {"deployed_sha":"0"*40}),
                         ("get_deployed_version", {"run_id":"outside-run"})]:
        result = await client.call_tool(tool, params)
        if result["records"] or not result["missing_reason"]:
            sys.exit("FAIL: invalid request accepted")
    if legacy:
        old = GuardedEvidenceClient(PlatformClient(source, legacy))
        if (await old.call_tool("get_deployed_version", {}))["records"]:
            sys.exit("FAIL: legacy deployment attributed")
        print("PASS: unregistered run remains unattributed")
    print("PASS: blocked restricted path, unrelated SHA and unrelated run")


if __name__ == "__main__":
    asyncio.run(check(sys.argv[1]))
