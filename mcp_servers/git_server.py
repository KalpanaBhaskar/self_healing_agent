import os
from pathlib import Path

from fastmcp import FastMCP

mcp = FastMCP("read-only git evidence")


def _root() -> Path:
    return Path(os.getenv("INCIDENT_BUNDLE", "/app/input")).resolve()


@mcp.tool
def list_changes() -> list[str]:
    """List recorded change manifests from the bundle."""
    return [str(path.relative_to(_root())) for path in sorted(_root().rglob("*"))
            if path.is_file() and path.suffix.lower() in {".json", ".patch", ".diff", ".yaml", ".yml"}]


@mcp.tool
def read_file(relative_path: str) -> str:
    """Read a file only when it is inside the incident bundle."""
    root = _root()
    target = (root / relative_path).resolve()
    if target != root and root not in target.parents:
        raise PermissionError("Path escapes the incident bundle")
    if not target.is_file():
        raise FileNotFoundError(relative_path)
    return target.read_text(encoding="utf-8")


if __name__ == "__main__":
    mcp.run()
