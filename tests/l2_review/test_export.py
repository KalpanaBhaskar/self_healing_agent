"""Unit tests for level2.review.export.render_readable_export."""

from __future__ import annotations

from copy import deepcopy
import html
import json
import unittest

from level2.review import package
from level2.review.export import render_readable_export
from tests.l2_review.test_package import (
    _make_confirmed,
    _make_false_alarm,
    _make_uncertain,
)


class TestReadableExport(unittest.TestCase):
    def test_confirmed_export_contains_core_sections_and_not_applied(self) -> None:
        raw = _make_confirmed()
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        output = render_readable_export(pkg)

        self.assertTrue(output.startswith("<!doctype html>"))
        self.assertIn("</html>", output)
        for heading in (
            "1. Incident Overview",
            "2. Diagnosis",
            "3. Impact",
            "4. Proposed Action",
            "5. Safety and Recovery",
            "6. Evidence and Trace",
            "7. Complete Package Data",
        ):
            self.assertIn(heading, output)
        self.assertIn("sample-confirmed", output)
        self.assertIn("pending_review", output)
        self.assertIn("NOT APPLIED", output)
        self.assertIn("Read amount instead of total.", output)
        self.assertIn("transform.py:7", output)

    def test_uncertain_export_preserves_confidence_and_uncertainties(self) -> None:
        raw = _make_uncertain()
        raw["ctx"]["report"]["uncertainties"] = ["Source contract version unknown"]
        raw["ctx"]["report"]["contradictions"] = ["Payload disagrees with older log"]
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        output = render_readable_export(pkg)

        self.assertIn("0.4", output)
        self.assertIn("Source contract version unknown", output)
        self.assertIn("Current input contract", output)
        self.assertIn("Payload disagrees with older log", output)
        self.assertIn("request evidence", output)

    def test_false_alarm_export_shows_not_required_and_not_applied(self) -> None:
        raw = _make_false_alarm()
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        output = render_readable_export(pkg)

        self.assertIn("sample-false_alarm", output)
        self.assertIn("false_alarm", output)
        self.assertIn("not_required_false_alarm", output)
        self.assertIn("NOT APPLIED", output)
        self.assertIn("no change", output)

    def test_evidence_citations_trace_and_usage_preserved(self) -> None:
        raw = _make_confirmed()
        raw["ctx"]["report"]["trace_ref"] = "output/traces/sample-confirmed.jsonl"
        raw["ctx"]["report"]["usage"] = {
            "model_name": "test-model",
            "total_tokens": 321,
            "duration_seconds": 1.25,
        }
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        output = render_readable_export(pkg)

        for ev_id in ("e1", "e2", "e3"):
            self.assertIn(ev_id, output)
        self.assertIn("output/traces/sample-confirmed.jsonl", output)
        self.assertIn("test-model", output)
        self.assertIn("321", output)
        self.assertIn("1.25", output)

    def test_unknown_extra_fields_appear_in_complete_json_section(self) -> None:
        raw = _make_confirmed()
        raw["ctx"]["custom_upstream_note"] = "keep-me-visible"
        raw["impact"]["extra_graph_stats"] = {"nodes": 7}
        raw["advice"]["reassessment_minutes"] = 30
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        output = render_readable_export(pkg)

        self.assertIn("custom_upstream_note", output)
        self.assertIn("keep-me-visible", output)
        self.assertIn("extra_graph_stats", output)
        self.assertIn("reassessment_minutes", output)

    def test_masked_values_remain_masked(self) -> None:
        raw = _make_confirmed()
        raw["ctx"]["report"]["evidence"][0]["payload"]["log_text"] = (
            "Authorization: Bearer [MASKED_SECRET] api_key=[REDACTED]"
        )
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        output = render_readable_export(pkg)

        self.assertIn("Bearer [MASKED_SECRET]", output)
        self.assertIn("api_key=[REDACTED]", output)

    def test_html_escaping_prevents_injection(self) -> None:
        malicious = '<script>alert("xss")</script>'
        raw = _make_confirmed()
        raw["ctx"]["report"]["root_cause"] = malicious
        raw["ctx"]["report"]["evidence"][0]["payload"]["log_text"] = f"Log {malicious}"
        raw["advice"]["rationale"] = malicious
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        output = render_readable_export(pkg)

        self.assertNotIn("<script>alert(", output)
        self.assertIn(html.escape(malicious, quote=True), output)

    def test_missing_optional_information_is_disclosed_not_invented(self) -> None:
        raw = _make_uncertain()
        raw["ctx"]["report"].pop("confidence", None)
        raw["ctx"]["report"].pop("missing_evidence", None)
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        output = render_readable_export(pkg)

        self.assertIn("Not provided", output)
        self.assertIn("Not provided in this package.", output)

    def test_export_does_not_mutate_input_package(self) -> None:
        raw = _make_confirmed()
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        snapshot = deepcopy(pkg)

        _ = render_readable_export(pkg)
        self.assertEqual(pkg, snapshot)

    def test_rejects_non_dict_package(self) -> None:
        with self.assertRaises(ValueError):
            render_readable_export(["not", "a", "dict"])  # type: ignore[arg-type]

    def test_complete_json_block_round_trips_original_package(self) -> None:
        raw = _make_confirmed()
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        output = render_readable_export(pkg)

        marker = '<summary>Expand full original approval package (JSON)</summary>\n    <pre>'
        start = output.index(marker) + len(marker)
        end = output.index("</pre>", start)
        recovered = json.loads(html.unescape(output[start:end]))
        self.assertEqual(recovered, pkg)
