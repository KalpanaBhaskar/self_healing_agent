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

        # The decision log survives a restart even between recording and queuing.
        for item in self.decisions.list_decisions():
            if item["decision"] == REQUEST:
                try:
                    self.follow_up(item["run_id"], item["package_version"])
                except (ValueError, FileNotFoundError):
                    logging.warning("Cannot resume review for %s", item["run_id"])

    def follow_up(self, rid, parent):
        with self.lock:
            p = self.load(rid, parent)
            inc = p["ctx"]["incident_id"]
            handoff = self.returns.get_return_handoff(inc, rid, parent)
            if not handoff:
                self.returns.ensure_return_for_decision(p, self.decisions)
                handoff = self.returns.get_return_handoff(inc, rid, parent)
            if handoff["status"] == "linked" or self.jobs.get(rid) == "pending":
                return
            version = handoff["next_version"]
            if version != parent + 1 or not handoff["read_only"]:
                raise ValueError("Unexpected return handoff")
            # Recover a crash between publishing the report and linking the log.
            if self.file(rid, version).exists():
                self.returns.link_child_package(self.load(rid, version), parent_version=parent)
                return
            ctx = context(p["ctx"]["report"], version, handoff["review_question"])
            self.jobs[rid] = "pending"
            self.worker.submit(self.generate, rid, ctx, parent)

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
            report = json.loads(source.read_text(encoding="utf8"))
            if report["run_id"] != rid:
                raise ValueError("Mismatched report")
            group = json.loads(marker.read_text(encoding="utf8"))
            if group:
                report["incident_group"] = group
            ctx = context(report)
            self.jobs[rid] = "pending"
            self.worker.submit(self.generate, rid, ctx)

    def generate(self, rid, ctx, parent=None):
        try:
            advisor = advise
            if ctx["report"].get("environment") in ("postgres-lab", "replay"):
                from functools import partial
                from level2.advice import AdviceConfig
                model = ctx["report"]["usage"]["model_name"]
                if model not in ("openai/gpt-oss-120b", "openai/gpt-oss-20b"):
                    raise ValueError("Unknown drill model")
                advisor = partial(advise, config=AdviceConfig(model_name=model))
            result = assemble(ctx, analyze, advisor, package)
            meta = result["advice"]["metadata"]
            if meta["error"] or not meta["token_usage"]["total_tokens"]:
                code = re.search(r"HTTP [0-9]{3}", str(meta["error"]))
                raise RuntimeError(code.group() if code else "Groq unavailable")
            path = self.file(rid, ctx["version"])
            data = json.dumps(result, indent=2, allow_nan=False)
            readable = render_readable_export(result)
            with self.lock:
                publish(path, data)
                publish(path.with_suffix(".html"), readable)
                if parent:
                    self.returns.link_child_package(result, parent_version=parent)
                self.jobs.pop(rid, None)
        except Exception as exc:
            logging.warning("Level 2 review failed for %s (%s)", rid, str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
            status = "rate_limit" if str(exc) == "HTTP 429" else "failed"
            with self.lock:
                self.jobs[rid] = status
        finally:
            if not parent:
                (self.folder / (rid + ".pending")).unlink(missing_ok=True)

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
                self.follow_up(rid, version)

    def page(self, rid, version):
        p = self.load(rid, version)
        incident = p["ctx"]["incident_id"]
        decision = self.decisions.get_decision(incident, rid, version)
        latest = self.latest(rid)
        links = " · ".join(
            f'<a href="/review/{rid}/v/{n}">v{n}</a>' if n != version else f"<strong>v{n}</strong>"
            for n in range(1, latest + 1))
        progress = ""
        if decision and decision["decision"] == REQUEST and latest == version:
            job = self.jobs.get(rid)
            if job == "pending":
                progress = f'<p>Checking the saved evidence for v{version+1}. This page refreshes automatically.</p>'
            else:
                message = "Groq reached its rate limit. Wait a minute." if job == "rate_limit" else "Follow-up incomplete."
                progress = f"""<p>{message} Your question is saved.</p>
                <form method="post" action="/review/retry">
                <input type="hidden" name="run_id" value="{rid}">
                <input type="hidden" name="package_version" value="{version}">
                <button>Retry investigation</button></form>"""
        answer = ""
        if version > 1:
            old = self.load(rid, version - 1)["advice"]
            advice = p["advice"]
            answer = f"""<h2>Follow-up on v{version-1}</h2>
            <strong>{html.escape(p["ctx"]["review_question"])}</strong>
            <p>{html.escape(advice["rationale"])}</p>
            <p>Previous action · {html.escape(old["action"])}<br>
            Current action · {html.escape(advice["action"])}</p>
            <small>Based on the original run’s saved evidence.</small>"""
        page = render_versioned_review_page_html(p, self.decisions, self.returns)
        if progress and job == "pending":
            page = page.replace("</head>", f'<meta http-equiv="refresh" content="5;url=/review/{rid}"></head>', 1)
        meta = p["advice"]["metadata"]
        check = "Verification passed" if meta["verification_passed"] else "Verification inconclusive — check the evidence"
        labels = {"approve":"Approved", "reject":"Rejected", REQUEST:"More investigation requested"}
        status = labels[decision["decision"]] if decision else None
        if status:
            page = page.replace("pending_review", html.escape(status), 2)
        base = f"/review/{rid}/v/{version}"
        provenance = html.escape(p["ctx"]["report"].get("drill_source", ""))
        if not status:
            label = "No decision needed" if p["approval_status"] == "not_required_false_alarm" else "Awaiting review"
            page = page.replace(p["approval_status"], label, 2)
        nav = f"""<section class="card reviewMenu">
        <div class="reviewActions"><a href="/">← Incidents</a>
        <a class="coverageBack" href="/coverage">Groq coverage</a>
        <a href="{base}/export" download>Download HTML</a>
        <a href="/api{base}" download>Download JSON</a>
        <a class="decide" href="#human-review-decisions">Review decision ↓</a></div>
        <p class="muted">{provenance + ' · ' if provenance else ''}Groq · {html.escape(meta['model_name'])} · {meta['token_usage']['total_tokens']:,} tokens · {check}</p>
        <strong>Versions · {links}</strong> &nbsp; · &nbsp; No changes applied{progress}{answer}</section>"""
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
        if path not in ("/review/decision", "/review/generate", "/review/retry"):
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
            if path == "/review/retry":
                self.reviews.follow_up(rid, int(form["package_version"]))
            elif path == "/review/generate":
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
                p = store.load(rid, version)
                path = store.file(rid, version).with_suffix(".html")
                if not path.exists():
                    return self.reply(render_readable_export(p))
                return self.reply(path.read_text(encoding="utf8"))
            if not api and not suffix:
                return self.reply(store.page(rid,version))
            return self.send_error(404)
        except FileNotFoundError:
            return self.send_error(404)
        except (KeyError, ValueError):
            return self.send_error(422)
