"""Run-pinned repository tools. No tool accepts a repository URL, branch or command."""
import ast
import difflib
import json

from adapters.runtime_source import locate
from adapters.git_repository import checked_sha
from adapters.git_snapshot import DIRECTORY, in_scope

TOOLS = frozenset({"get_deployed_version", "get_last_healthy_version", "get_recent_commits",
                   "get_changed_files", "get_commit_diff", "get_file_content",
                   "find_symbol", "get_config_changes", "get_runtime_location"})


def snapshot(sha, repository):
    path = DIRECTORY / (checked_sha(sha) + ".json")
    if not path.is_file():
        raise ValueError("Committed snapshot unavailable. Refresh Git evidence on the host.")
    obj = json.loads(path.read_text(encoding="utf8"))
    if obj["repository"] != repository or obj["sha"] != sha or obj["history"][0] != sha:
        raise ValueError("Snapshot identity mismatch")
    if not all(in_scope(p) for p in obj["files"]):
        raise ValueError("Invalid snapshot scope")
    return obj


def git_evidence(tool, args, row, environment, *, frame=None):
    head, base = row["deployed_sha"], row["base_sha"]
    if (not head or row["environment"] != environment or row["git_state"] != "clean"
            or head != row["build_head"] or not row["deployment_id"]):
        raise ValueError("No verified deployed revision for this run")
    checked_sha(head)
    if base and (not row["baseline_run_id"] or not row["baseline_verified"]):
        base = None
    if args.get("deployed_sha", head) != head or args.get("base_sha", base) != base:
        raise ValueError("Revision outside this run's verified deployment pair")
    info = dict(deployed_sha=head, base_sha=base, repository=row["repository"])
    if tool == "get_deployed_version":
        return "deployment_metadata", dict(info, deployment_id=str(row["deployment_id"]),
            image_id=row["image_id"], environment=environment, baseline_run_id=row["baseline_run_id"])
    if tool == "get_last_healthy_version":
        if not base:
            raise ValueError("No verified healthy baseline")
        return "git_baseline", dict(info, baseline_run_id=row["baseline_run_id"])
    deployed = snapshot(head, row["repository"])
    if tool == "get_runtime_location":
        if not frame or not in_scope(frame["path"]):
            raise ValueError("Missing application frame")
        text = deployed["files"][frame["path"]]
        previous = None
        if base:
            try:
                previous = snapshot(base, row["repository"])["files"].get(frame["path"])
            except (ValueError, OSError):
                pass
        location = locate(frame, text, previous)
        if previous and location.get("sql_source_line"):
            index = location["sql_source_line"] - 1
            old = previous.splitlines()
            location["sql_reference_changed"] = (
                index < len(old) and old[index] != text.splitlines()[index]
                and location["column"] not in previous
            )
        lineage = deployed.get("lineage", [])
        if location.get("requested_path") and lineage and lineage[0] == head and base in lineage:
            # Require exactly one change to the failing file across the entire range.
            chain = lineage[:lineage.index(base)+1]
            try:
                versions = [snapshot(sha,row["repository"])["files"][frame["path"]] for sha in chain]
            except (KeyError,ValueError,OSError):
                versions = []
            edits = [chain[i] for i in range(len(versions)-1) if versions[i] != versions[i+1]]
            if len(edits) == 1:
                location.update(introducing_sha=edits[0], compared_commits=chain)
        return "code_location", dict(info, **location)
    if tool == "get_recent_commits":
        return "git_history", dict(info, commits=deployed["history"][:5])
    if tool in ("get_file_content", "find_symbol"):
        sha = args.get("sha", head)
        if not sha or sha not in (head, base):
            raise ValueError("File revision outside verified pair")
        files = deployed["files"] if sha == head else snapshot(base, row["repository"])["files"]
        path = args.get("path")
        if path is not None and (not in_scope(path) or path not in files):
            raise ValueError("File outside deployment source scope")
        if tool == "find_symbol":
            symbol = args["symbol"]
            if not symbol.isidentifier():
                raise ValueError("Expected a symbol name")
            matches = []
            for p, text in files.items():
                if p.endswith(".py") and (not path or p == path):
                    try:
                        tree = ast.parse(text)
                    except SyntaxError:
                        continue
                    for node in ast.walk(tree):
                        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and node.name == symbol:
                            matches.append(dict(path=p, line=node.lineno, end=node.end_lineno))
            if not matches:
                raise ValueError("Symbol not located in parsed files")
            return "git_symbol", dict(sha=sha, symbol=symbol, matches=matches[:10])
        start = args.get("line", 1)
        if not path or type(start) is not int or start < 1:
            raise ValueError("Provide a path and positive start line")
        lines = files[path].splitlines()
        if start > len(lines):
            raise ValueError("Line outside source file")
        return "git_source", dict(sha=sha, path=path, line=start,
                                  excerpt="\n".join(lines[start-1:start+19])[:2000])
    if not base:
        raise ValueError("No verified healthy baseline")
    before = snapshot(base, row["repository"])["files"]
    after = deployed["files"]
    changed = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
    if tool == "get_changed_files":
        return "git_changes", dict(info, files=changed)
    if tool == "get_config_changes":
        changed = [p for p in changed if p.endswith((".toml",".yaml",".yml","/Dockerfile"))]
    elif tool != "get_commit_diff":
        raise ValueError("Unknown tool")
    diff = ""
    for path in changed[:6]:
        a = before.get(path,"").splitlines()
        b = after.get(path,"").splitlines()
        diff += "\n".join(difflib.unified_diff(a,b,"a/"+path,"b/"+path,lineterm="")) + "\n"
        if len(diff) > 4000:
            break
    kind = "git_config" if tool == "get_config_changes" else "git_diff" if changed else "git_no_changes"
    return kind, dict(info, files=changed, diff=diff[:4000], truncated=len(diff)>4000 or len(changed)>6,
                      summary=f"{len(changed)} changed file(s) in inspected scope. Causality unverified.")
