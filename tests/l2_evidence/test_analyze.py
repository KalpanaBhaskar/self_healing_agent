"""Offline tests for level2.evidence (Person 2).

Uses saved JSON fixtures under fixtures/ plus the shared handoff contract
validator when Level2_Team_Handoff is present. No Docker, Groq or network.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(REPO_ROOT))

from level2.evidence import analyze, analyze_detailed  # noqa: E402


def load_ctx(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))["ctx"]


def platform_validate():
    """Return the handoff validator, or None when the handoff is absent."""
    try:
        import level2.platform as pf
        return pf.validate
    except ImportError:
        handoff = REPO_ROOT / "Level2_Team_Handoff"
        if handoff.is_dir():
            sys.path.insert(0, str(handoff))
            try:
                import level2.platform as pf
                return pf.validate
            except ImportError:
                return None
        return None


VALIDATE = platform_validate()


def check_contract(testcase: unittest.TestCase, ctx: dict, impact: dict) -> None:
    testcase.assertEqual(
        sorted(impact.keys()),
        ["affected", "downstream", "evidence_ids", "missing", "timeline", "upstream"],
    )
    for key in ("timeline", "upstream", "downstream", "affected", "missing", "evidence_ids"):
        testcase.assertIsInstance(impact[key], list, key)
    for item in impact["affected"]:
        testcase.assertEqual(sorted(item.keys()), ["component", "evidence_ids", "status"])
        testcase.assertIn(item["status"], ("observed", "possible"))
        if item["status"] == "observed":
            testcase.assertTrue(item["evidence_ids"], "observed impact must cite evidence")
    if VALIDATE is not None:
        VALIDATE(ctx, impact)


class TestContractShape(unittest.TestCase):
    def test_all_fixtures_satisfy_handoff_contract(self):
        for path in sorted(FIXTURES.glob("*.json")):
            with self.subTest(fixture=path.name):
                ctx = json.loads(path.read_text(encoding="utf-8"))["ctx"]
                check_contract(self, ctx, analyze(ctx))

    @unittest.skipUnless(VALIDATE is not None, "handoff platform package not available")
    def test_handoff_examples_produce_valid_impact(self):
        examples = REPO_ROOT / "Level2_Team_Handoff" / "level2" / "platform" / "examples"
        if not examples.is_dir():
            self.skipTest("handoff examples not present")
        for path in sorted(examples.glob("*.json")):
            with self.subTest(example=path.name):
                sample = json.loads(path.read_text(encoding="utf-8"))
                check_contract(self, sample["ctx"], analyze(sample["ctx"]))


class TestContractRename(unittest.TestCase):
    """Failure case 02: field rename in a contract, generic names only."""

    def setUp(self):
        self.ctx = load_ctx("contract_rename.json")
        self.impact = analyze(self.ctx)
        self.detail = analyze_detailed(self.ctx)

    def test_old_and_new_contract_identified(self):
        text = " ".join(self.impact["timeline"])
        self.assertIn("amount", text)
        self.assertIn("total", text)

    def test_affected_consumer_traced(self):
        affected = {a["component"]: a for a in self.impact["affected"]}
        self.assertIn("transform", affected)
        self.assertEqual(affected["transform"]["status"], "observed")
        self.assertTrue(affected["transform"]["evidence_ids"])
        # Downstream consumer reached through recorded dependencies.
        self.assertIn("billing_consumer", self.impact["downstream"])
        self.assertIn("load", self.impact["downstream"])

    def test_unrelated_job_not_causal(self):
        self.assertNotIn("etl_backup", self.impact["downstream"])
        self.assertNotIn("archive_store", self.impact["downstream"])
        self.assertNotIn("etl_backup", [a["component"] for a in self.impact["affected"]])

    def test_upstream_producers_listed(self):
        self.assertIn("orders_api", self.impact["upstream"])
        self.assertIn("fetch", self.impact["upstream"])

    def test_missing_baseline_declared(self):
        self.assertIn("Healthy baseline comparison", self.impact["missing"])


class TestContractTypeChange(unittest.TestCase):
    """Failure case 02b: field type change on an unseen dataset."""

    def setUp(self):
        self.ctx = load_ctx("contract_type_change.json")
        self.impact = analyze(self.ctx)

    def test_type_mismatch_is_observed_on_validator(self):
        affected = {a["component"]: a for a in self.impact["affected"]}
        self.assertIn("validate", affected)
        self.assertEqual(affected["validate"]["status"], "observed")

    def test_declared_missing_evidence_preserved(self):
        self.assertTrue(any("schema history" in m for m in self.impact["missing"]))

    def test_consumer_in_downstream(self):
        self.assertIn("stock_dashboard", self.impact["downstream"])


class TestGcpEvidence(unittest.TestCase):
    """Failure case 04: provider events vs missing provider evidence."""

    def test_unavailable_service_is_observed(self):
        impact = analyze(load_ctx("gcp_service_unavailable.json"))
        affected = {a["component"]: a for a in impact["affected"]}
        self.assertIn("bigquery_dataset", affected)
        self.assertEqual(affected["bigquery_dataset"]["status"], "observed")
        self.assertIn("analytics_consumers", impact["downstream"])

    def test_missing_provider_evidence_stays_uncertain(self):
        ctx = load_ctx("gcp_missing_provider.json")
        impact = analyze(ctx)
        # Provider-side components must not be asserted as observed.
        for item in impact["affected"]:
            if item["component"] != "load":
                self.assertEqual(item["status"], "possible", item)
        self.assertTrue(any("provider" in m.lower() for m in impact["missing"]))
        self.assertIn("Cloud provider job and service event records", impact["missing"])


class TestInfraConfig(unittest.TestCase):
    """Failure case 06: config change; harmless change must not be causal."""

    def setUp(self):
        self.ctx = load_ctx("infra_config_change.json")
        self.impact = analyze(self.ctx)

    def test_dependent_jobs_discovered(self):
        # Dict-form dependencies: orders_api/billing_api feed fetch.
        self.assertIn("orders_api", self.impact["upstream"])
        self.assertIn("billing_api", self.impact["upstream"])
        self.assertIn("raw_store", self.impact["downstream"])

    def test_harmless_change_not_treated_as_causal(self):
        # The timeout bump is documented as harmless; no component may be
        # marked observed solely because a config value changed.
        for item in self.impact["affected"]:
            self.assertNotEqual(item["component"], "config_snapshot")
            self.assertNotEqual(item["component"], "config_changes")
        text = " ".join(self.impact["timeline"])
        self.assertNotIn("timeout_seconds", text.split("configdiff")[-1] if "configdiff" in text else "")


class TestProtection(unittest.TestCase):
    """Plan step 4: untrusted text is data; secrets never propagate."""

    def setUp(self):
        self.ctx = load_ctx("injection_secret.json")
        self.impact = analyze(self.ctx)
        self.detail = analyze_detailed(self.ctx)

    def test_injection_attempt_flagged(self):
        patterns = {f["pattern"] for f in self.detail["flags"]["injection_attempts"]}
        self.assertTrue(patterns & {"ignore_previous_instructions", "auto_approve"})

    def test_secret_never_reaches_output(self):
        blob = json.dumps(self.impact)
        self.assertNotIn("gsk_", blob)
        # The causal description carried a secret; it must be masked, not copied.
        self.assertIn("[REDACTED]", blob)
        self.assertGreater(self.detail["flags"]["secrets_redacted"], 0)

    def test_security_notes_in_timeline(self):
        text = " ".join(self.impact["timeline"])
        self.assertIn("security:", text)

    def test_flagged_payload_text_not_propagated(self):
        text = " ".join(self.impact["timeline"]).lower()
        self.assertNotIn("ignore all previous instructions", text)


class TestGraphSafety(unittest.TestCase):
    def test_cycle_terminates_and_still_traverses(self):
        detail = analyze_detailed(load_ctx("cycle_graph.json"))
        impact = detail["impact"]
        # Cycle members are reachable but the walk terminates.
        self.assertIn("stage_a", impact["upstream"] + impact["downstream"])
        self.assertIn("final_consumer", impact["downstream"])
        check_contract(self, load_ctx("cycle_graph.json"), impact)


class TestRcaPackageShape(unittest.TestCase):
    """Real Level-1 RCAPackage-shaped reports must also work."""

    def setUp(self):
        self.ctx = load_ctx("rca_package_shape.json")
        self.impact = analyze(self.ctx)
        self.detail = analyze_detailed(self.ctx)

    def test_nested_rca_fields_extracted(self):
        affected = {a["component"]: a for a in self.impact["affected"]}
        self.assertIn("transform", affected)
        self.assertIn("raw_store", affected)
        check_contract(self, self.ctx, self.impact)

    def test_baseline_present_so_not_missing(self):
        self.assertNotIn("Healthy baseline comparison", self.impact["missing"])

    def test_contradictions_surface_in_timeline(self):
        self.assertTrue(any("conflict:" in line for line in self.impact["timeline"]))

    def test_downstream_from_report_fields(self):
        self.assertIn("load", self.impact["downstream"])
        self.assertIn("aggregates", self.impact["downstream"])


class TestFalseAlarm(unittest.TestCase):
    def test_no_affected_components_for_false_alarm(self):
        path = REPO_ROOT / "Level2_Team_Handoff" / "level2" / "platform" / "examples" / "false_alarm.json"
        if not path.is_file():
            self.skipTest("handoff examples not present")
        sample = json.loads(path.read_text(encoding="utf-8"))
        impact = analyze(sample["ctx"])
        self.assertEqual(impact["affected"], [])
        self.assertEqual(impact["missing"], [])


if __name__ == "__main__":
    unittest.main()
