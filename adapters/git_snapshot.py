"""Export bounded committed text for the read-only Docker reviewer, never the checkout."""
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from adapters.git_repository import Repository, ROOT, MAX_FILE, allowed, checked_sha

DIRECTORY = ROOT / "output" / "git-snapshots"


def in_scope(path):
    return allowed(path) and (
        (path.startswith("data_platform/") and
         (path.endswith((".py", ".yaml", ".yml", ".toml")) or path == "data_platform/Dockerfile"))
        or (path.startswith("database/migrations/") and path.endswith(".sql")))


def export(repo, sha, directory=DIRECTORY, cache=None):
    checked_sha(sha)
    cache = {} if cache is None else cache
    files = {}
    size = 0
    for path, blob in repo.files(sha).items():
        if not in_scope(path):
            continue
        if blob not in cache:
            if int(repo._git("cat-file", "-s", blob)) > MAX_FILE:
                raise ValueError("Oversized source in deployment scope")
            cache[blob] = repo._git("cat-file", "blob", blob).decode("utf-8-sig")
        size += len(cache[blob])
        if size > 2_000_000 or len(files) >= 250:
            raise ValueError("Deployment snapshot exceeds scope")
        files[path] = cache[blob]
    history = repo._git("rev-list", "--max-count=5", sha, "--").decode().splitlines()
    lineage = []
    for line in repo._git("rev-list", "--parents", "--first-parent", "--max-count=20", sha, "--").decode().splitlines():
        fields = line.split()
        lineage.append(fields[0])
        if len(fields) != 2:  # do not infer a unique introduction across merges
            break
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf8", dir=directory, delete=False) as f:
        json.dump(dict(repository=repo.slug, sha=sha, history=history, lineage=lineage, files=files), f)
    os.replace(f.name, directory / (sha + ".json"))


def main():
    repo = Repository("local")
    remote = repo._git("remote", "get-url", "origin").decode().strip()
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?", remote)
    if not match:
        raise SystemExit("Expected a GitHub origin without credentials")
    repo.slug = match.group(1)
    import sys
    history = ([checked_sha(sys.argv[1])] if len(sys.argv) > 1 else
               repo._git("rev-list", "--max-count=12", "HEAD", "--").decode().splitlines())
    cache = {}
    for sha in history:
        export(repo, sha, cache=cache)
    print(f"Prepared {len(history)} committed snapshots for {repo.slug}")


if __name__ == "__main__":
    main()
