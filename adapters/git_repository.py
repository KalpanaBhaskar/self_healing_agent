"""Read committed source only. Repository settings belong to the operator."""
import base64
import difflib
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request

ROOT = Path(__file__).resolve().parents[1]
MAX_FILE = 128 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
SHA = re.compile("[0-9a-f]{40}")
NAME = re.compile("[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,99}")


class RepositoryError(RuntimeError):
    pass


def checked_sha(value):
    if not SHA.fullmatch(value):
        raise ValueError("Expected a full 40-character commit SHA")
    return value


def allowed(path):
    parts = path.split("/")
    return (len(path) <= 240 and all(NAME.fullmatch(s) for s in parts)
            and not re.search(r"secret|credential|private[_-]?key|password|(^|[./_-])env([./_-]|$)", path, re.I)
            and (Path(path).suffix.lower() in {".py", ".sql", ".yaml", ".yml", ".toml",
                                               ".js", ".ts", ".java", ".go", ".md", ".ps1"}
                 or parts[-1] == "Dockerfile"))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Repository:
    def __init__(self, provider=None, *, root=None, branch=None):
        self.provider = provider or os.getenv("REPOSITORY_PROVIDER", "local")
        self.root = Path(root or os.getenv("GIT_REPOSITORY", ROOT)).resolve()
        self.branch = branch or os.getenv("REPOSITORY_BRANCH", "main")
        owner = os.getenv("REPOSITORY_OWNER", "KalpanaBhaskar")
        name = os.getenv("REPOSITORY_NAME", "self_healing_agent")
        if self.provider not in {"local", "github"}:
            raise ValueError("Choose local or github")
        if not (NAME.fullmatch(owner) and NAME.fullmatch(name)
                and all(NAME.fullmatch(x) and ".." not in x for x in self.branch.split("/"))):
            raise ValueError("Invalid repository or branch")
        self.slug = owner + "/" + name
        if self.provider == "local" and not (self.root / ".git").exists():
            raise RepositoryError("GIT_REPOSITORY must be a Git checkout root")

    def _git(self, *args):
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP","HOME","USERPROFILE"}}
        env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1",
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        result = subprocess.run(["git","--no-pager","--no-replace-objects",*args],
                                cwd=self.root, env=env, capture_output=True, timeout=12)
        if result.returncode or len(result.stdout) > MAX_RESPONSE:
            raise RepositoryError("Local Git read failed or exceeded the response limit")
        return result.stdout

    def _get(self, endpoint):
        headers = {"User-Agent":"incident-review", "Accept":"application/vnd.github+json"}
        token = os.getenv("REPOSITORY_GITHUB_TOKEN")
        if token:
            headers["Authorization"] = "Bearer " + token
        request = Request("https://api.github.com/repos/" + self.slug + endpoint, headers=headers)
        try:
            with build_opener(NoRedirect).open(request, timeout=15) as response:
                body = response.read(MAX_RESPONSE + 1)
        except HTTPError as exc:
            raise RepositoryError(f"GitHub HTTP {exc.code}. Check access, quota and repository settings.") from None
        except URLError:
            raise RepositoryError("GitHub unreachable. Check internet access.") from None
        if len(body) > MAX_RESPONSE:
            raise RepositoryError("GitHub response too large")
        return json.loads(body)

    def history(self, limit=5):
        if not 1 <= limit <= 20:
            raise ValueError("Choose 1 to 20 commits")
        if self.provider == "github":
            result = self._get("/commits?" + urlencode({"sha":self.branch, "per_page":limit}))
            return [checked_sha(row["sha"]) for row in result]
        data = self._git("rev-list", f"--max-count={limit}", "refs/heads/" + self.branch, "--")
        return [checked_sha(s) for s in data.decode().splitlines()]

    def files(self, commit):
        """Return allowed paths and blob IDs, excluding symlinks and submodules."""
        checked_sha(commit)
        if self.provider == "github":
            tree = self._get(f"/git/trees/{commit}?recursive=1")
            if tree.get("truncated"):
                raise RepositoryError("Incomplete GitHub tree")
            rows = ((e["mode"], e["sha"], e["path"]) for e in tree["tree"])
        else:
            raw = self._git("ls-tree", "-r", "-z", commit, "--")
            rows = ((s.split(" ",1)[0], s.split("\t",1)[0].split()[-1], s.split("\t",1)[1])
                    for s in raw.decode("utf8","replace").split("\0") if s)
        return {path:checked_sha(blob) for mode,blob,path in rows
                if mode in {"100644","100755"} and allowed(path)}

    def read(self, commit, path):
        if not allowed(path):
            raise PermissionError("Restricted file or invalid path")
        blob = self.files(commit).get(path)
        if not blob:
            raise FileNotFoundError("Regular source file missing at this revision")
        if self.provider == "github":
            data = self._get("/git/blobs/" + blob)
            if data.get("encoding") != "base64" or data["size"] > MAX_FILE:
                raise RepositoryError("Unsupported or oversized file")
            content = base64.b64decode(data["content"])
        else:
            if int(self._git("cat-file","-s",blob)) > MAX_FILE:
                raise RepositoryError("Oversized file")
            content = self._git("cat-file","blob",blob)
        if len(content) > MAX_FILE or b"\0" in content:
            raise RepositoryError("Not a supported text file")
        return content.decode("utf-8-sig")

    def changed_files(self, base, target):
        before, after = self.files(base), self.files(target)
        return sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))

    def diff(self, base, target, path):
        a, b = (self.read(sha,path).splitlines(keepends=True) for sha in (base,target))
        return "".join(difflib.unified_diff(a,b,fromfile=base+"/"+path,tofile=target+"/"+path))
