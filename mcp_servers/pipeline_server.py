import json
import os
from pathlib import Path

from fastmcp import FastMCP

mcp = FastMCP("read-only pipeline")


def _root() -> Path:
    return Path(os.getenv("INCIDENT_BUNDLE", "/app/input")).resolve()


@mcp.tool
def get_runs(limit: int = 20) -> list[dict]:
    """Read pipeline run records from the bundle."""
    if limit < 1 or limit > 100:
        raise ValueError("limit must be between 1 and 100")
    candidates = sorted(_root().glob("*run*.json")) + sorted(_root().glob("runs/*.json"))
    runs = []
    for path in candidates[:limit]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            runs.append(value if isinstance(value, dict) else {"record": value})
        except (json.JSONDecodeError, OSError):
            continue
    return runs


@mcp.tool
def get_run(run_id: str) -> dict:
    """Get one run record only by an explicitly supplied run ID."""
    for path in _root().rglob("*.json"):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if isinstance(value, dict) and str(value.get("run_id", value.get("id", ""))) == run_id:
            return value
    raise LookupError("Run not found")


if __name__ == "__main__":
    mcp.run()
