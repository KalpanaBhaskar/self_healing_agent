"""Local Level 2 review. Only the investigation worker calls Groq."""
import html
import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from level2.platform import assemble, context, validate
from level2.evidence import analyze
from level2.advice import advise
from level2.review import package
from level2.review.decisions import ReviewDecisionLog, DuplicateDecisionError, StaleVersionError
from level2.review.returns import ReviewReturnLog, render_versioned_review_page_html
from level2.review.export import render_readable_export

ID = r"[A-Za-z0-9_-]{1,100}"
ROUTE = re.compile(rf"(/api)?/review/({ID})(?:/v/([1-9][0-9]{{0,5}}))?(/history|/export)?")
REQUEST = "request_more_investigation"


def publish(path, text):
    # Publish complete files only. One worker owns this directory.
    if not path.exists():
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf8")
        tmp.replace(path)


class Reviews:
    def __init__(self, root):
        self.root = Path(root)
        self.folder = self.root / "level2"
        self.folder.mkdir(exist_ok=True)
        db = self.root / "review.sqlite3"
        self.decisions = ReviewDecisionLog(db)
        self.returns = ReviewReturnLog(db)
        self.lock = threading.RLock()
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.jobs = {}
        for marker in self.folder.glob("*.pending"):
            try:
                self.submit(marker.stem)
            except (ValueError, FileNotFoundError):
                logging.warning("Could not resume missing report %s", marker.stem)

    def busy(self):
        with self.lock:
            return "pending" in self.jobs.values()

    def file(self, rid, version):
        if not re.fullmatch(ID, rid):
            raise ValueError("Invalid run")
        return self.folder / f"{rid}_level2_v{version}_approval_package.json"

    def latest(self, rid):
        version = 1
        while self.file(rid, version + 1).exists():
            version += 1
        return version

    def submit(self, rid, group=None):
        with self.lock:
            if self.file(rid, 1).exists() or self.jobs.get(rid) == "pending":
                return
            source = self.root / (rid + "_approval_package.json")
            if not source.is_file():
                raise FileNotFoundError
            marker = self.folder / (rid + ".pending")
            publish(marker, json.dumps(group, default=str))
            self.jobs[rid] = "pending"
            self.worker.submit(self.generate, source, marker)

    def generate(self, source, marker):
        rid = marker.stem
        try:
            report = json.loads(source.read_text(encoding="utf8"))
            if report["run_id"] != rid:
                raise ValueError("Mismatched report")
            group = json.loads(marker.read_text(encoding="utf8"))
            if group:
                report["incident_group"] = group
            result = assemble(context(report), analyze, advise, package)
            meta = result["advice"]["metadata"]
            if meta["error"] or not meta["token_usage"]["total_tokens"]:
                code = re.search(r"HTTP [0-9]{3}", str(meta["error"]))
                raise RuntimeError(code.group() if code else "Groq unavailable")
            path = self.file(rid, 1)
            data = json.dumps(result, indent=2, allow_nan=False)
            publish(path.with_suffix(".html"), render_readable_export(result))
            publish(path, data)
            status = None
        except Exception as exc:
            logging.warning("Level 2 review failed for %s (%s)", rid, str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
            status = "rate_limit" if str(exc) == "HTTP 429" else "failed"
        with self.lock:
            marker.unlink(missing_ok=True)
            if status:
                self.jobs[rid] = status
            else:
                self.jobs.pop(rid, None)

    def load(self, rid, version):
        p = json.loads(self.file(rid, version).read_text(encoding="utf8"))
        if p["ctx"]["run_id"] != rid or p["version"] != version:
            raise ValueError("Mismatched package")
        validate(p["ctx"], p["impact"], p["advice"], p)
        return p

    def decide(self, form):
        with self.lock:
            rid = form["run_id"]
            version = int(form["package_version"])
            if version != self.latest(rid):
                raise StaleVersionError("Open the latest version before deciding.")
            p = self.load(rid, version)
            if p["ctx"]["incident_id"] != form["incident_id"]:
                raise ValueError("Wrong incident")
            saved = self.decisions.record_decision(
                p, decision=form["decision"], reviewer=form["reviewer"],
                reason=form["reason"], review_question=form.get("review_question") or None,
                current_version=version)
            if saved["decision"] == REQUEST:
                self.returns.ensure_return_for_decision(p, self.decisions)

    def page(self, rid, version):
        p = self.load(rid, version)
        incident = p["ctx"]["incident_id"]
        decision = self.decisions.get_decision(incident, rid, version)
        if decision and decision["decision"] == REQUEST:
            if not self.returns.get_return_handoff(incident, rid, version):
                self.returns.ensure_return_for_decision(p, self.decisions)
        page = render_versioned_review_page_html(p, self.decisions, self.returns)
        meta = p["advice"]["metadata"]
        check = "Verification passed" if meta["verification_passed"] else "Verification inconclusive — check the evidence"
        labels = {"approve":"Approved", "reject":"Rejected", REQUEST:"More investigation requested"}
        status = labels[decision["decision"]] if decision else None
        if status:
            page = page.replace("pending_review", html.escape(status), 2)
        base = f"/review/{rid}/v/{version}"
        nav = f"""<section class="card"><a href="/">Dashboard</a> ·
        <a href="{base}/export" download>Download HTML</a> ·
        <a href="/api{base}" download>Download JSON</a> ·
        <a href="#human-review-decisions">Review decision</a>
        <p>Groq · {html.escape(meta['model_name'])} · {meta['token_usage']['total_tokens']} tokens · {check}</p>
        <strong>{html.escape(status or ('No decision required' if p['approval_status'] == 'not_required_false_alarm' else 'Review the evidence below'))}</strong> · No changes applied</section>"""
        return page.replace('<section class="card" id="incident-overview">', nav + '<section class="card" id="incident-overview">', 1)


class ReviewRoutes:
    def reply(self, data, code=200, mime="text/html"):
        body = data.encode("utf8")
        self.send_response(code)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = urlsplit(self.path).path
        host = self.headers.get("Host","")
        if host not in ("localhost:8501", "127.0.0.1:8501") or self.headers.get("Origin") != "http://"+host:
            return self.send_error(403)
        if path not in ("/review/decision", "/review/generate"):
            return self.send_error(404)
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            return self.send_error(415)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 16384:
                return self.send_error(413)
            pairs = parse_qsl(self.rfile.read(size).decode(), keep_blank_values=True,
                              strict_parsing=True, max_num_fields=8)
            form = dict(pairs)
            rid = form["run_id"]
            if len(form) != len(pairs) or not re.fullmatch(ID, rid):
                raise ValueError
            if path == "/review/generate":
                self.reviews.submit(rid, self.groups().get(rid))
            else:
                self.reviews.decide(form)
        except (DuplicateDecisionError, StaleVersionError):
            return self.reply("This version is closed. Reload the review to see the latest decision.",409)
        except (KeyError, ValueError, FileNotFoundError):
            return self.reply("Check the incident, reviewer and reason. Include a question when requesting more investigation. False alarms cannot be reviewed.",422)
        self.send_response(303)
        self.send_header("Location", "/review/"+rid)
        self.end_headers()

    def review_get(self, match):
        api, rid, number, suffix = match.groups()
        store = self.reviews
        version = int(number) if number else store.latest(rid)
        try:
            if not api and not suffix and not number and not store.file(rid, 1).exists():
                if not (store.root / (rid+"_approval_package.json")).is_file():
                    return self.send_error(404)
                job = store.jobs.get(rid)
                head = '<meta charset="utf-8"><title>Level 2 review</title><main style="font:18px system-ui;margin:10% auto;max-width:600px"><a href="/">Dashboard</a><h1>Level 2 review</h1>'
                if job == "pending":
                    return self.reply(head+'<meta http-equiv="refresh" content="4">Preparing impact analysis and Groq advice. Groq may need a few minutes if quota is busy. This page refreshes automatically.</main>',202)
                message = "Review failed. Check Groq availability and reviewer logs before retrying." if job else "This saved report has no Level 2 review yet."
                if job == "rate_limit":
                    message = "Groq reached its rate limit (HTTP 429). Wait a minute before retrying. No recommendation was saved."
                return self.reply(head+f"""{message}<p>Generating a review sends selected evidence to Groq and uses API quota.</p>
                <form method="post" action="/review/generate"><input type="hidden" name="run_id" value="{rid}"><button>Generate review</button></form></main>""")
            if api and suffix != "/export":
                p = store.load(rid,version)
                if suffix == "/history":
                    inc = p["ctx"]["incident_id"]
                    p = dict(decisions=store.decisions.list_decisions(incident_id=inc,run_id=rid),
                             lineage=store.returns.get_lineage(inc,rid,decision_log=store.decisions))
                return self.reply(json.dumps(p, indent=2), mime="application/json")
            if not api and suffix == "/export":
                path = store.file(rid,version)
                if path.exists():
                    return self.reply(path.with_suffix(".html").read_text(encoding="utf8"))
            if not api and not suffix:
                return self.reply(store.page(rid,version))
            return self.send_error(404)
        except FileNotFoundError:
            return self.send_error(404)
        except (KeyError, ValueError):
            return self.send_error(422)
