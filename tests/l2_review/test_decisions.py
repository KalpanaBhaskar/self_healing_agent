"""Unit tests for level2.review.decisions (Phase 3 persistent review log)."""

from __future__ import annotations

from copy import deepcopy
import html
from pathlib import Path
import tempfile
import unittest

from level2.review import package
from level2.review.decisions import (
    DecisionValidationError,
    DuplicateDecisionError,
    ReviewDecisionLog,
    StaleVersionError,
    render_review_page_html,
)
from tests.l2_review.test_package import (
    _make_confirmed,
    _make_false_alarm,
    _make_uncertain,
)


class TestReviewDecisions(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "review_decisions.sqlite3"
        self.log = ReviewDecisionLog(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _confirmed_pkg(self, version: int = 1) -> dict:
        raw = _make_confirmed()
        raw["ctx"]["version"] = version
        if version > 1:
            raw["ctx"]["review_question"] = "Confirm units?"
        return package(raw["ctx"], raw["impact"], raw["advice"])

    def _uncertain_pkg(self, version: int = 1) -> dict:
        raw = _make_uncertain()
        raw["ctx"]["version"] = version
        return package(raw["ctx"], raw["impact"], raw["advice"])

    def test_approve_decision_recorded_and_never_applied(self) -> None:
        pkg = self._confirmed_pkg()
        snapshot = deepcopy(pkg)

        rec = self.log.record_decision(
            pkg,
            decision="approve",
            reviewer="alice@example.com",
            reason="Verified field mapping against raw payload.",
            timestamp="2026-12-27T10:00:00Z",
        )
        self.assertEqual(rec["decision"], "approve")
        self.assertEqual(rec["reviewer"], "alice@example.com")
        self.assertEqual(rec["package_version"], 1)
        self.assertIsNone(rec["review_question"])
        self.assertEqual(rec["timestamp"], "2026-12-27T10:00:00Z")
        self.assertEqual(pkg, snapshot)
        self.assertIs(pkg["applied"], False)
        self.assertEqual(pkg["approval_status"], "pending_review")

    def test_reject_decision_recorded(self) -> None:
        pkg = self._confirmed_pkg()
        rec = self.log.record_decision(
            pkg,
            decision="reject",
            reviewer="bob@example.com",
            reason="Units mismatch needs manual verification first.",
        )
        self.assertEqual(rec["decision"], "reject")
        self.assertEqual(rec["reviewer"], "bob@example.com")

    def test_request_more_investigation_recorded_with_question(self) -> None:
        pkg = self._uncertain_pkg()
        rec = self.log.record_decision(
            pkg,
            decision="request_more_investigation",
            reviewer="carol@example.com",
            reason="Contract baseline is missing.",
            review_question="Which field name is in the agreed API contract?",
        )
        self.assertEqual(rec["decision"], "request_more_investigation")
        self.assertEqual(
            rec["review_question"],
            "Which field name is in the agreed API contract?",
        )

    def test_missing_reviewer_reason_or_question_rejected(self) -> None:
        pkg = self._uncertain_pkg()
        with self.assertRaises(DecisionValidationError):
            self.log.record_decision(pkg, decision="approve", reviewer="   ", reason="ok")
        with self.assertRaises(DecisionValidationError):
            self.log.record_decision(pkg, decision="reject", reviewer="alice", reason="")
        with self.assertRaises(DecisionValidationError):
            self.log.record_decision(
                pkg,
                decision="request_more_investigation",
                reviewer="alice",
                reason="need contract",
                review_question="   ",
            )

    def test_invalid_decision_value_rejected(self) -> None:
        pkg = self._confirmed_pkg()
        with self.assertRaises(DecisionValidationError):
            self.log.record_decision(
                pkg,
                decision="auto_apply",
                reviewer="alice",
                reason="bad value",
            )

    def test_duplicate_and_conflicting_decisions_rejected(self) -> None:
        pkg = self._confirmed_pkg()
        self.log.record_decision(pkg, decision="approve", reviewer="alice", reason="Looks good")

        with self.assertRaises(DuplicateDecisionError):
            self.log.record_decision(
                pkg,
                decision="approve",
                reviewer="alice",
                reason="Duplicate submission",
            )

        with self.assertRaises(DuplicateDecisionError):
            self.log.record_decision(
                pkg,
                decision="reject",
                reviewer="bob",
                reason="Conflicting decision",
            )

    def test_stale_package_version_rejected(self) -> None:
        v1 = self._confirmed_pkg(version=1)
        v2 = self._confirmed_pkg(version=2)

        # Mismatch against explicit current_version
        with self.assertRaises(StaleVersionError):
            self.log.record_decision(
                v1,
                decision="approve",
                reviewer="alice",
                reason="Reviewed old version",
                current_version=2,
            )

        # Once v2 has been decided, v1 is also rejected as outdated
        self.log.record_decision(
            v2,
            decision="approve",
            reviewer="alice",
            reason="Reviewed v2",
            current_version=2,
        )
        with self.assertRaises(StaleVersionError):
            self.log.record_decision(
                v1,
                decision="reject",
                reviewer="bob",
                reason="Late decision on v1",
            )

    def test_persistence_across_reopen_and_history_preserved(self) -> None:
        v1 = self._confirmed_pkg(version=1)
        v2 = self._confirmed_pkg(version=2)
        self.log.record_decision(
            v1,
            decision="request_more_investigation",
            reviewer="alice",
            reason="Need units",
            review_question="Is amount in cents or dollars?",
        )
        self.log.record_decision(
            v2,
            decision="approve",
            reviewer="bob",
            reason="Units confirmed.",
            current_version=2,
        )

        reopened = ReviewDecisionLog(self.db_path)
        history = reopened.list_decisions(
            incident_id=v1["ctx"]["incident_id"],
            run_id=v1["ctx"]["run_id"],
        )
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["package_version"], 1)
        self.assertEqual(history[0]["decision"], "request_more_investigation")
        self.assertEqual(history[1]["package_version"], 2)
        self.assertEqual(history[1]["decision"], "approve")

    def test_ui_renders_form_before_decision_and_locked_escaped_result_after(self) -> None:
        pkg = self._confirmed_pkg()
        before = render_review_page_html(pkg, self.log)
        self.assertIn('data-decision-form="true"', before)
        self.assertIn('value="approve"', before)
        self.assertIn('value="reject"', before)
        self.assertIn('value="request_more_investigation"', before)

        malicious = '<script>alert("xss")</script>'
        self.log.record_decision(
            pkg,
            decision="reject",
            reviewer=f"eve {malicious}",
            reason=f"Bad patch {malicious}",
        )
        after = render_review_page_html(pkg, self.log)
        self.assertNotIn('data-decision-form="true"', after)
        self.assertIn('data-decision-recorded="true"', after)
        self.assertIn("Rejected · Not applied", after)
        self.assertNotIn("<script>alert(", after)
        self.assertIn(html.escape(malicious, quote=True), after)
        self.assertIn("NOT APPLIED", after)

    def test_false_alarm_hides_controls_and_rejects_all_decisions(self) -> None:
        raw = _make_false_alarm()
        pkg = package(raw["ctx"], raw["impact"], raw["advice"])
        self.assertEqual(pkg["approval_status"], "not_required_false_alarm")

        page = render_review_page_html(pkg, self.log)
        self.assertIn("No approval required — False alarm", page)
        self.assertIn(
            "No human approval, rejection, or follow-up request is required for this package.",
            page,
        )
        self.assertNotIn('data-decision-form="true"', page)
        self.assertNotIn("<form", page.lower())
        self.assertNotIn("<button", page.lower())

        for decision, question in (
            ("approve", None),
            ("reject", None),
            ("request_more_investigation", "Should we check again?"),
        ):
            with self.subTest(decision=decision):
                with self.assertRaises(DecisionValidationError) as ctx:
                    self.log.record_decision(
                        pkg,
                        decision=decision,
                        reviewer="alice@example.com",
                        reason="Attempted decision on false alarm.",
                        review_question=question,
                    )
                self.assertIn("No approval required — False alarm", str(ctx.exception))

        self.assertEqual(self.log.list_decisions(), [])
