import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import httpx

from dashboard.reviews import Reviews, ReviewRoutes, ROUTE


class ReviewTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Reviews(tmp.name)
        self.addCleanup(self.store.worker.shutdown)
        store = self.store

        class Handler(ReviewRoutes, BaseHTTPRequestHandler):
            reviews = store

            def groups(self):
                return {}

            def do_GET(self):
                self.review_get(ROUTE.fullmatch(self.path))

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}",
                                 headers={"Host":"localhost:8501","Origin":"http://localhost:8501"},
                                 trust_env=False)
        self.addCleanup(self.http.close)
        self.prepare("confirmed")

    def prepare(self, name):
        p = json.loads(Path(f"level2/platform/examples/{name}.json").read_text())
        p["advice"]["metadata"] = dict(model_name="fixture", verification_passed=True,
                                      token_usage=dict(total_tokens=10), error=None)
        self.rid = p["ctx"]["run_id"]
        self.url = "/review/" + self.rid
        self.form = dict(run_id=self.rid, incident_id=p["ctx"]["incident_id"], package_version="1",
                         decision="approve", reviewer="tester", reason="checked")
        self.path = self.store.file(self.rid, 1)
        self.path.write_text(json.dumps(p))

    def post(self, **data):
        return self.http.post("/review/decision", data={**self.form, **data}).status_code

    def test_approve(self):
        before = self.path.read_bytes()
        self.assertIn("Reviewer identity", self.http.get(self.url + "/v/1").text)
        self.assertEqual(self.post(reason=""), 422)
        self.assertEqual(self.post(package_version="2"), 409)
        self.assertEqual(self.post(incident_id="other"), 422)
        self.assertEqual(self.post(), 303)
        self.assertEqual(self.post(), 409)
        self.assertNotIn("Reviewer identity", self.http.get(self.url).text)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.http.get("/api"+self.url).json()["applied"])

    def test_reject(self):
        self.assertEqual(self.post(decision="reject"), 303)
        entries = self.http.get("/api"+self.url+"/history").json()["decisions"]
        self.assertEqual(entries[0]["decision"], "reject")

    def test_return(self):
        self.assertEqual(self.post(decision="request_more_investigation"),422)
        original = self.path.read_bytes()
        advice = json.loads(original)["advice"]
        with patch("dashboard.reviews.advise", return_value=advice) as model:
            self.assertEqual(self.post(decision="request_more_investigation",review_question="Why?"),303)
            self.store.worker.submit(lambda: None).result(timeout=10)
            self.assertEqual(model.call_args.args[0]["review_question"], "Why?")
            self.assertEqual(model.call_args.args[0]["version"], 2)
            self.store.follow_up(self.rid, 1)
            model.assert_called_once()
        item = self.store.returns.get_return_handoff(self.form["incident_id"],self.rid,1)
        self.assertEqual(item["status"], "linked")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertIn("Follow-up on v1", self.http.get(self.url).text)
        self.assertIn("Why?", self.http.get(self.url+"/v/2/export").text)
        self.assertIn("Reviewer identity", self.http.get(self.url).text)
        self.assertEqual(self.post(),409)
        self.assertEqual(self.post(package_version="2"),303)

    def test_follow_up_retry(self):
        advice = json.loads(self.path.read_bytes())["advice"]
        failed = {**advice, "metadata":{"error":"HTTP 429"}}
        with patch("dashboard.reviews.advise", side_effect=[failed,advice]):
            self.assertEqual(self.post(decision="request_more_investigation",review_question="Why?"),303)
            self.store.worker.submit(lambda: None).result(timeout=10)
            self.assertIn("Retry investigation", self.http.get(self.url).text)
            self.assertEqual(self.store.latest(self.rid),1)
            self.assertEqual(self.http.post("/review/retry",data=self.form).status_code,303)
            self.store.worker.submit(lambda: None).result(timeout=10)
        self.assertEqual(self.store.latest(self.rid),2)
        self.assertEqual(len(self.store.decisions.list_decisions()),1)

    def test_false_alarm(self):
        self.prepare("false_alarm")
        self.assertEqual(self.post(),422)
        self.assertNotIn("Reviewer identity", self.http.get(self.url).text)

    def test_external_post(self):
        self.http.headers["Origin"] = "https://example.org"
        self.assertEqual(self.post(),403)

    def test_no_simulated_package(self):
        p = json.loads(self.path.read_text())
        self.path.unlink()
        (self.store.root/(self.rid+"_approval_package.json")).write_text(json.dumps(p["ctx"]["report"]))
        with patch("dashboard.reviews.advise",return_value={**p["advice"],"metadata":{"error":"HTTP 429"}}):
            self.store.submit(self.rid)
            self.store.worker.shutdown()
        self.assertFalse(self.path.exists())
        self.assertIn("HTTP 429",self.http.get(self.url).text)
