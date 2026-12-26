"""Task 1A smoke test. Print metadata only, never file content or credentials."""
import argparse
import sys
import subprocess

from adapters.git_repository import Repository, RepositoryError


def check(provider):
    repo = Repository(provider)
    history = repo.history(3)
    if not history:
        raise RepositoryError("Empty branch")
    head = history[0]
    print(f"{provider}: {repo.slug if provider == 'github' else repo.root.name} / {repo.branch}")
    print("Latest commits:", " ".join(x[:12] for x in history))
    files = repo.files(head)
    if not files:
        raise RepositoryError("No supported source files")
    sample = "data_platform/datasets/weather.py"
    if sample not in files:
        sample = sorted(files)[0]
    source = repo.read(head, sample)
    print(f"PASS: {len(files)} allowed files. Read {sample} ({len(source.splitlines())} lines).")
    if len(history) > 1:
        changed = repo.changed_files(history[1],head)
        print(f"PASS: {len(changed)} allowed files changed since previous listed commit.")
    for path in (".env","data_platform/.env","../README.md"):
        try:
            repo.read(head,path)
        except PermissionError:
            continue
        raise RepositoryError("Unsafe path check failed")
    print("PASS: environment files and path traversal blocked.")
    return head,files,source


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=["local","github","both"], default="both")
    provider = parser.parse_args().provider
    try:
        if provider == "both":
            local = check("local")
            remote = check("github")
            if local != remote:
                raise RepositoryError("Snapshots differ. Check local branch and GitHub branch before comparing.")
            print("PASS: matching commit, allowed file inventory and sample content.")
        else:
            check(provider)
    except (OSError, ValueError, RepositoryError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"FAIL: {exc}")


if __name__ == "__main__":
    main()
