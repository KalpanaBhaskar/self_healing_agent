"""Operator-only isolated Git history. No write access from the reviewer."""
import json
import re
import subprocess
import sys
import time
from uuid import uuid4

from adapters.git_repository import ROOT, Repository
from adapters.git_snapshot import export

COMPOSE = ["docker","compose","--env-file",str(ROOT/"data_platform/.env"),
           "-f",str(ROOT/"data_platform/compose.yaml")]
EXPECTED = dict(multi="confirmed",lookup="confirmed",sql="probable",config="inconclusive",
                docs="unrelated",undeployed="unrelated",unknown="inconclusive",upstream="unrelated")
OUTAGE = """from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(503)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        self.wfile.write(b'{"error":"temporarily unavailable"}')
server=HTTPServer(("127.0.0.1",0),Handler)
threading.Thread(target=server.serve_forever,daemon=True).start()
import data_platform.flow as flow
flow.URL="http://127.0.0.1:"+str(server.server_port)
from data_platform.lab_flow import lab
lab()
"""


def run(*args,cwd=ROOT,stdin=None):
    p = subprocess.run(args,cwd=cwd,input=stdin,capture_output=True,timeout=150)
    if p.returncode:
        raise RuntimeError(args[0]+" failed: "+p.stderr.decode("utf8","replace")[-650:])
    return p.stdout.decode("utf8").strip()


def sql(query,*params):
    return run(*COMPOSE,"exec","-T","labdb","psql","-X","-Atq","-U","postgres","-d","platform",
               "-v","ON_ERROR_STOP=1",*params,stdin=query.encode())


class Lab:
    def __init__(self):
        ident = uuid4().hex[:12]
        self.dir = ROOT/"output"/"git-lab"/ident
        self.root = self.dir/"repo"
        self.root.mkdir(parents=True)
        self.images = []
        self.git("init","-q","-b","main")
        self.repo = Repository("local",root=self.root)
        self.repo.slug = "local/lab-"+ident
        self.source = self.root/"data_platform"
        main = Repository("local",root=ROOT)
        head = main._git("rev-parse","HEAD").decode().strip()
        for path in main.files(head):
            if path.startswith("data_platform/") and path.endswith(".py"):
                target = self.root/path
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(main._git("show",head+":"+path))
        for path in ("datasets/cities.json","requirements.txt"):
            (self.source/path).write_bytes(main._git("show",head+":data_platform/"+path))
        (self.root/".dockerignore").write_text(".git\n")
        (self.root/"Dockerfile").write_text("""FROM shaashtra-platform-labrunner:latest
COPY data_platform/ /app/data_platform/
ARG DEPLOYMENT_ID
ARG GIT_HEAD
ARG GIT_STATE
LABEL platform.deployment=$DEPLOYMENT_ID
ENV PLATFORM_GIT_HEAD=$GIT_HEAD PLATFORM_GIT_STATE=$GIT_STATE PLATFORM_DEPLOYMENT_ID=$DEPLOYMENT_ID
""")
        self.mapping = self.source/"mapping.py"
        self.mapping.write_text('def read_value(payload):\n    return payload["current"]["temperature_2m"]\n')
        self.replace("validation.py","        changed = load(",
            "        from .mapping import read_value\n        read_value(parsed.model_dump())\n        changed = load(")
        print("Isolated repository:",self.root.relative_to(ROOT))
        self.commit("Add reading transformation")

    def git(self,*args):
        return run("git","-c","user.name=Lab","-c","user.email=lab@example.invalid",
                   "-c","core.autocrlf=false",*args,cwd=self.root)

    def replace(self,path,old,new):
        file = self.source/path
        text = file.read_text(encoding="utf8")
        if text.count(old)!=1:
            raise RuntimeError("Runner template changed: "+path)
        file.write_text(text.replace(old,new),encoding="utf8")

    def commit(self,message):
        self.git("add","--all")
        self.git("commit","--quiet","--no-gpg-sign","-m",message)
        self.sha = self.git("rev-parse","HEAD")
        export(self.repo,self.sha)
        print("Commit",self.sha[:10],message)
        return self.sha

    def build(self,tracked=True):
        if self.git("status","--porcelain"):
            raise RuntimeError("Uncommitted lab changes")
        uid = str(uuid4())
        tag = "shaashtra-git-lab:"+uid
        run("docker","build","-q","-t",tag,"--build-arg","DEPLOYMENT_ID="+(uid if tracked else ""),
            "--build-arg","GIT_HEAD="+(self.sha if tracked else ""),
            "--build-arg","GIT_STATE="+("clean" if tracked else "unknown"),".",cwd=self.root)
        self.images.append(tag)
        image = run("docker","image","inspect","--format","{{.Id}}",tag)
        if tracked:
            sql("""INSERT INTO observability.deployments
                  (deployment_id,repository,environment,image_id,git_head,git_state)
                  VALUES (:'id',:'repo','lab',:'image',:'head','clean');""",
                "-v","id="+uid,"-v","repo="+self.repo.slug,"-v","image="+image,"-v","head="+self.sha)
        return tag

    def execute(self,tag,fail=False,outage=False):
        overlay = self.dir/"override.json"
        overlay.write_text(json.dumps({"services":{"labrunner":{"image":tag}}}))
        cmd = ["python","-c",OUTAGE] if outage else []
        args = [*COMPOSE,"-f",str(overlay),"--profile","lab","run","--rm","-T","--no-deps","labrunner",*cmd]
        proc = subprocess.run(args,capture_output=True,timeout=150)
        logs = (proc.stdout+proc.stderr).decode("utf8","replace")
        match = re.search(r"Lab run ([0-9a-f-]{36})",logs)
        if not match:
            raise RuntimeError("No Prefect run ID. "+logs[-450:])
        rid = match[1]
        state = sql("SELECT status FROM observability.runs WHERE run_id=:'id';","-v","id="+rid)
        print("Run",rid,state)
        if state != ("failed" if fail else "success") or bool(proc.returncode)!=fail:
            raise RuntimeError("Unexpected lab state. Check Prefect run "+rid)
        return rid

    def exercise(self,case):
        if case=="config":
            (self.source/"settings.toml").write_text('field="temperature_2m"\n')
            self.mapping.write_text('import tomllib\nfrom pathlib import Path\ndef read_value(payload):\n'
                '    name=tomllib.loads(Path(__file__).with_name("settings.toml").read_text())["field"]\n'
                '    return payload["current"][name]\n')
            self.commit("Read field setting")
        healthy = self.build()
        self.execute(healthy)
        target = healthy
        introduced = None
        if case in ("multi","lookup","undeployed","unknown"):
            self.replace("mapping.py","temperature_2m","air_temperature")
            introduced = self.commit("Update observation mapping")
        if case in ("multi","docs"):
            (self.root/"README.md").write_text("Release notes.\n")
            self.commit("Add documentation")
        if case=="sql":
            self.replace("datasets/weather.py","city,source_time,temperature_c,","city,source_time,ambient_c,")
            self.commit("Revise destination mapping")
        if case=="config":
            self.replace("settings.toml","temperature_2m","air_temperature")
            self.commit("Change field setting")
        if case not in ("undeployed","upstream"):
            target = self.build(case!="unknown")
        failed = self.execute(target,fail=True,outage=case in ("docs","undeployed","upstream"))
        self.execute(healthy)
        report = ROOT/"output"/"integrated"/(failed+"_approval_package.json")
        deadline = time.monotonic()+240
        while not report.exists() and time.monotonic()<deadline:
            time.sleep(2)
        if not report.exists():
            raise RuntimeError("Report pending. Check reviewer logs for "+failed)
        result = json.loads(report.read_text(encoding="utf8"))
        verdict = result["git_attribution"]
        print(verdict["status"],verdict["reason"])
        print("Responsible revision:",verdict["responsible_sha"] or "none")
        if (verdict["status"]!=EXPECTED[case] or result["applied"] or not result["read_only_enforced"]
                or result["usage"]["model_provider"]!="groq"
                or result["usage"]["llm_calls"] < 2 or result["usage"]["total_tokens"] < 1
                or verdict["responsible_sha"] != (introduced if case in ("lookup","multi") else None)):
            raise RuntimeError("Unexpected attribution or report safety status for "+failed)
        print("PASS",case,"- inspect Weather Lab run",failed)


def main(case):
    run("docker","image","inspect","--format","{{.Id}}","shaashtra-platform-labrunner:latest")
    if not sql("SELECT to_regclass('observability.deployments');"):
        raise RuntimeError("Start the platform and lab first")
    for name in EXPECTED if case=="all" else [case]:
        if name not in EXPECTED:
            raise ValueError("Unknown case")
        lab = Lab()
        try:
            lab.exercise(name)
        finally:
            for tag in lab.images:
                subprocess.run(["docker","image","rm",tag],capture_output=True,timeout=30)


if __name__=="__main__":
    main(sys.argv[1])
