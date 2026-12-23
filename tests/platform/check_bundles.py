"""Check local export integrity without contacting external services."""
import hashlib
import json
from pathlib import Path
from uuid import UUID


def check(folder):
    def read(name):
        return json.loads((folder / name).read_text(encoding="utf8"))

    manifest = read("manifest.json")
    rid = str(UUID(folder.name))
    if not (manifest["run_id"] == read("signal.json")["run_id"] == read("run.json")["run_id"] == rid):
        raise ValueError("Inconsistent run identifiers")
    for name, checksum in manifest["sha256"].items():
        path = folder / name
        if path.resolve().parent != folder.resolve() or hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError(f"File integrity check failed for {name}")
    print(rid, "OK", len(manifest["sha256"]), "files")


if __name__ == "__main__":
    bundles = list(Path("output/runs").glob("*/manifest.json"))
    if not bundles:
        raise SystemExit("Export a run first")
    for bundle in bundles:
        check(bundle.parent)
