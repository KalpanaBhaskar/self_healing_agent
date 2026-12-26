"""Match a Python traceback to its deployed AST without running repository code."""
import ast
import difflib
import re

from adapters.git_snapshot import in_scope

FRAME = re.compile(r'^\s*File "/app/(data_platform/[a-zA-Z0-9_./-]+\.py)", line (\d{1,7}), in ([A-Za-z_]\w*)\s*$', re.M)


def application_frame(logs):
    """Keep only a unique innermost application frame from actual error tracebacks."""
    frames = []
    for entry in logs:
        message = entry.get("message", "")
        if entry.get("level", 0) < 40 or "Traceback (most recent call last):" not in message:
            continue
        tail = message.rsplit("Traceback (most recent call last):", 1)[1]
        matches = FRAME.findall(tail)
        if not matches:
            continue
        path, line, symbol = matches[-1]
        if not in_scope(path):
            continue
        frame = dict(path=path, line=int(line), function=symbol)
        errors = re.findall(r"^KeyError: ['\"]([a-zA-Z_]\w{0,79})['\"]\s*$", tail, re.M)
        if errors:
            frame["missing_key"] = errors[-1]
        if "UndefinedColumn" in tail:
            sql = re.search(r'column "(\w+)" .*?does not exist\s*\nLINE (\d{1,5}):', tail)
            if sql:
                frame.update(column=sql[1], sql_line=int(sql[2]))
        if frame not in frames:
            frames.append(frame)
    return frames[0] if len(frames) == 1 else None


def function_at(text, name, line):
    parsed = ast.parse(text)
    matches = [n for n in ast.walk(parsed) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name == name and n.lineno <= line <= n.end_lineno]
    if len(matches) != 1:
        raise ValueError("Ambiguous or missing traceback function")
    return matches[0]


def lookup(node):
    """Recognise only literal single-line dictionary lookups on a named input."""
    fields = []
    while isinstance(node, ast.Subscript):
        if not isinstance(node.slice, ast.Constant) or not isinstance(node.slice.value, str):
            return None
        fields.insert(0, node.slice.value)
        node = node.value
    if isinstance(node, ast.Name) and fields:
        return node.id, fields


def single_lookup(fn, line):
    found = [lookup(n) for n in ast.walk(fn) if isinstance(n, ast.Subscript)
             and n.lineno == n.end_lineno == line]
    # A nested subscript also contains the shorter prefix as a child.
    if not found or None in found:
        return None
    root, path = max(found, key=lambda item:len(item[1]))
    if len(found) != len(path) or any(r != root or p != path[:len(p)] for r,p in found):
        return None
    if root not in {arg.arg for arg in fn.args.args + fn.args.posonlyargs + fn.args.kwonlyargs}:
        return None
    if any(isinstance(n, ast.Name) and n.id == root and isinstance(n.ctx, ast.Store)
           for n in ast.walk(fn)):
        return None
    return root, path


def locate(frame, text, previous):
    line, name = frame["line"], frame["function"]
    fn = function_at(text, name, line)
    lines = text.splitlines()
    result = dict(path=frame["path"], function=name, line=line, comparison="unavailable")
    if previous is not None:
        result["comparison"] = "unchanged file" if previous == text else "changed file"
    # PostgreSQL reports a statement-relative line. Resolve it only for literal SQL.
    if frame.get("column") and frame.get("sql_line"):
        for call in ast.walk(fn):
            if not (isinstance(call, ast.Call) and call.lineno == line and call.args
                    and isinstance(call.func, ast.Attribute) and call.func.attr == "execute"):
                continue
            sql = call.args[0]
            if isinstance(sql, ast.Constant) and isinstance(sql.value, str):
                offset = frame["sql_line"] - 1
                pos = sql.lineno + offset
                if (0 <= offset < len(sql.value.splitlines()) and pos <= sql.end_lineno
                        and sql.value.splitlines()[offset].strip() == lines[pos-1].strip()
                        and re.search(r"\b"+re.escape(frame["column"])+r"\b", lines[pos-1])):
                    result.update(sql_source_line=pos, column=frame["column"])
    new = single_lookup(fn,line)
    if previous is None or previous == text or not new or new[1][-1] != frame.get("missing_key"):
        return result
    old_lines = previous.splitlines()
    for tag, i, j, k, end in difflib.SequenceMatcher(None, old_lines, lines).get_opcodes():
        if tag != "replace" or not (k == line-1 and end-k == j-i == 1):
            continue
        try:
            old = single_lookup(function_at(previous,name,i+1), i+1)
        except (ValueError, SyntaxError):
            continue
        if old and old[0] == new[0] and old[1][:-1] == new[1][:-1] and old[1] != new[1]:
            result.update(previous_line=i+1, previous_path=old[1], requested_path=new[1])
    return result
