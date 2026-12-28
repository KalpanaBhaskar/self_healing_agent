"""Unit tests for level2.review.summary (read-only Phase 2 summary UI)."""

from __future__ import annotations

from copy import deepcopy
import html
import unittest

from level2.review import package
from level2.review.summary import build_summary_view, render_summary_html
from tests.l2_review.test_package import (
    _make_confirmed,
    _make_false_alarm,
    _make_uncertain,
)


class TestReviewSummary(unittest.TestCase):
    def test_confirmed_summary_matches_package_and_links_graph(self) -> None:
        raw = _make_confirmed()
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        view = build_summary_view(pkg)
        page = render_summary_html(pkg)

        self.assertEqual(view["overview"]["incident_id"], "sample-confirmed")
        self.assertEqual(view["overview"]["run_id"], "sample-confirmed")
        self.assertEqual(view["overview"]["version"], 1)
        self.assertEqual(view["overview"]["incident_status"], "confirmed")
        self.assertEqual(view["overview"]["approval_status"], "pending_review")
        self.assertEqual(view["overview"]["applied_label"], "NOT APPLIED")
        self.assertEqual(view["summary"]["confidence"], 0.9)
        self.assertEqual(view["details"]["missing_graph_references"], [])

        # HTML content & expandable sections
        for text in (
            "A. Incident Overview",
            "B. Main Summary",
            "C. Uncertainties",
            "D. Expandable Details",
            "1. Exact Proposed Change and Target",
            "2. Risks",
            "3. Validation Steps",
            "4. Rollback Plan",
            "5. Impact and Affected Components",
            "6. Evidence References and Citations",
            "NOT APPLIED",
            "transform.py:7",
            "Read amount instead of total.",
            "0.9 (90%)",
        ):
            self.assertIn(text, page)

        # Evidence links resolve to graph node IDs
        for ev_id in ("e1", "e2", "e3"):
            self.assertIn(f'href="#evidence-node-{ev_id}"', page)
            self.assertIn(f'id="evidence-node-{ev_id}"', page)

        # No decision/action buttons exist in Phase 2
        self.assertNotIn("<button", page.lower())
        self.assertNotIn("approve", page.lower().replace("approval", ""))

    def test_uncertain_summary_surfaces_missing_evidence_and_no_invented_confidence(self) -> None:
        raw = _make_uncertain()
        raw["ctx"]["report"]["assumptions"] = ["Input schema unchanged since yesterday"]
        raw["ctx"]["report"]["limitations"] = ["No baseline contract available"]
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        view = build_summary_view(pkg)
        page = render_summary_html(pkg)

        self.assertEqual(view["summary"]["confidence"], 0.4)
        self.assertIn("Current input contract", page)
        self.assertIn("Input schema unchanged since yesterday", page)
        self.assertIn("No baseline contract available", page)
        self.assertIn("0.4 (40%)", page)

        # Missing confidence is shown as Unavailable, never fabricated
        raw_no_conf = _make_uncertain()
        raw_no_conf["ctx"]["report"].pop("confidence", None)
        pkg_no_conf = package(raw_no_conf["ctx"], raw_no_conf["impact"], raw_no_conf["advice"])
        self.assertEqual(build_summary_view(pkg_no_conf)["summary"]["confidence_display"], "Unavailable")

    def test_false_alarm_summary_shows_appropriate_notice(self) -> None:
        raw = _make_false_alarm()
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        page = render_summary_html(pkg)

        self.assertIn("false alarm", page.lower())
        self.assertIn("not_required_false_alarm", page)
        self.assertIn("No remediation proposal is permitted or required.", page)
        self.assertIn("NOT APPLIED", page)

    def test_unresolved_graph_reference_handled_gracefully(self) -> None:
        raw = _make_confirmed()
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        # Simulate a stale/dangling citation in a package passed directly to the renderer
        pkg["impact"]["evidence_ids"].append("missing-e99")
        view = build_summary_view(pkg)
        page = render_summary_html(pkg)

        self.assertEqual(view["details"]["missing_graph_references"], ["missing-e99"])
        self.assertIn("missing-e99 (unresolved)", page)
        self.assertIn("Unresolved reference", page)

    def test_masked_values_stay_masked_and_html_is_escaped(self) -> None:
        malicious = '<img src=x onerror="alert(1)">'
        raw = _make_confirmed()
        raw["ctx"]["report"]["root_cause"] = malicious
        raw["ctx"]["report"]["evidence"][0]["payload"]["log_text"] = (
            f"Bearer [MASKED_SECRET] {malicious}"
        )
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        page = render_summary_html(pkg)

        self.assertIn("Bearer [MASKED_SECRET]", page)
        self.assertNotIn('<img src=x onerror="alert(1)">', page)
        self.assertIn(html.escape(malicious, quote=True), page)

    def test_repeated_render_does_not_mutate_package(self) -> None:
        raw = _make_confirmed()
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        snapshot = deepcopy(pkg)

        first = render_summary_html(pkg)
        second = render_summary_html(pkg)
        self.assertEqual(first, second)
        self.assertEqual(pkg, snapshot)
