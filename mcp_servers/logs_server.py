import os
from pathlib import Path

from fastmcp import FastMCP

mcp = FastMCP("read-only logs")


def bundle_root() -> Path:
    return Path(os.getenv("INCIDENT_BUNDLE", "/app/input")).resolve()


def safe_read(relative_path: str) -> str:
    root = bundle_root()
    target = (root / relative_path).resolve()
    if target != root and root not in target.parents:
        raise PermissionError("Path escapes the incident bundle")
    if not target.is_file():
        raise FileNotFoundError(relative_path)
    return target.read_text(encoding="utf-8")


@mcp.tool
def query_logs(pattern: str = "", limit: int = 100) -> list[str]:
    """Search text logs only; no shell or write operations."""
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    matches = []
    for path in sorted(bundle_root().rglob("*")):
        if path.is_file() and path.suffix.lower() in {".log", ".txt", ".json"}:
            try:
                lines = safe_read(str(path.relative_to(bundle_root()))).splitlines()
            except (OSError, UnicodeDecodeError):
                continue
            matches.extend(line for line in lines if not pattern or pattern.lower() in line.lower())
            if len(matches) >= limit:
                break
    return matches[:limit]


@mcp.tool
def list_log_files() -> list[str]:
    """List text log files available in the read-only bundle."""
    root = bundle_root()
    return [str(path.relative_to(root)) for path in sorted(root.rglob("*"))
            if path.is_file() and path.suffix.lower() in {".log", ".txt", ".json"}]


if __name__ == "__main__":
    mcp.run()
