"""Unit tests for level2.review.returns (Phase 4 return handling & lineage)."""

from __future__ import annotations

from copy import deepcopy
import html
from pathlib import Path
import tempfile
import unittest

from level2.review import package
from level2.review.decisions import ReviewDecisionLog
from level2.review.returns import (
    ReturnConflictError,
    ReturnValidationError,
    ReviewReturnLog,
    render_versioned_review_page_html,
)
from tests.l2_review.test_package import _make_confirmed, _make_uncertain


class TestReviewReturns(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "review.sqlite3"
        self.decision_log = ReviewDecisionLog(self.db_path)
        self.return_log = ReviewReturnLog(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _uncertain_pkg(self, version: int = 1, review_question: str | None = None) -> dict:
        raw = _make_uncertain()
        raw["ctx"]["version"] = version
        raw["ctx"]["review_question"] = review_question
        return package(raw["ctx"], raw["impact"], raw["advice"])

    def _confirmed_pkg(self, version: int = 2, review_question: str | None = None) -> dict:
        raw = _make_confirmed()
        raw["ctx"]["incident_id"] = "sample-uncertain"
        raw["ctx"]["run_id"] = "sample-uncertain"
        raw["ctx"]["signal"]["run_id"] = "sample-uncertain"
        raw["ctx"]["report"]["incident_id"] = "sample-uncertain"
        raw["ctx"]["report"]["run_id"] = "sample-uncertain"
        raw["ctx"]["report"]["signal"]["run_id"] = "sample-uncertain"
        raw["ctx"]["version"] = version
        raw["ctx"]["review_question"] = review_question
        return package(raw["ctx"], raw["impact"], raw["advice"])

    def _record_return_decision(
        self,
        pkg: dict,
        question: str = "Which field name is in the contract?",
    ) -> dict:
        return self.decision_log.record_decision(
            pkg,
            decision="request_more_investigation",
            reviewer="alice@example.com",
            reason="Contract missing.",
            review_question=question,
            timestamp="2026-12-27T11:00:00Z",
        )

    def test_create_return_handoff_and_persistence(self) -> None:
        parent = self._uncertain_pkg(version=1)
        parent_snap = deepcopy(parent)
        dec = self._record_return_decision(parent)
        dec_snap = deepcopy(dec)

        ret = self.return_log.create_return_request(parent, dec)
        self.assertEqual(ret["status"], "awaiting_investigation")
        self.assertEqual(ret["parent_version"], 1)
        self.assertEqual(ret["child_version"], 2)
        self.assertEqual(ret["parent_decision_id"], dec["decision_id"])
        self.assertIsNone(ret["linked_at"])
        self.assertEqual(parent, parent_snap)
        self.assertEqual(dec, dec_snap)

        reopened = ReviewReturnLog(self.db_path)
        handoff = reopened.get_return_handoff("sample-uncertain", "sample-uncertain", 1)
        self.assertIsNotNone(handoff)
        self.assertIs(handoff["read_only"], True)
        self.assertEqual(handoff["next_version"], 2)
        self.assertEqual(handoff["review_question"], dec["review_question"])
        self.assertEqual(handoff["status"], "awaiting_investigation")

    def test_recovery_retry_for_same_decision_does_not_duplicate(self) -> None:
        parent = self._uncertain_pkg(version=1)
        dec = self._record_return_decision(parent)
        first = self.return_log.ensure_return_for_decision(parent, self.decision_log)
        second = self.return_log.ensure_return_for_decision(parent, self.decision_log)
        self.assertEqual(first["return_id"], second["return_id"])
        self.assertEqual(len(self.return_log.list_returns()), 1)

    def test_rejects_duplicate_or_conflicting_return_reservations(self) -> None:
        parent = self._uncertain_pkg(version=1)
        dec = self._record_return_decision(parent)
        self.return_log.create_return_request(parent, dec)

        # Different decision for same parent version
        other_dec = deepcopy(dec)
        other_dec["decision_id"] = "other-decision-id"
        with self.assertRaises(ReturnConflictError):
            self.return_log.create_return_request(parent, other_dec)

        # Same decision_id with conflicting question
        bad_dec = deepcopy(dec)
        bad_dec["review_question"] = "Different question?"
        with self.assertRaises(ReturnConflictError):
            self.return_log.create_return_request(parent, bad_dec)

        # Non-return decision rejected
        approve_dec = deepcopy(dec)
        approve_dec["decision"] = "approve"
        with self.assertRaises(ReturnValidationError):
            self.return_log.create_return_request(parent, approve_dec)

    def test_valid_link_child_package_and_idempotent_relink_vs_different_child(self) -> None:
        q = "Which field name is in the contract?"
        parent = self._uncertain_pkg(version=1)
        dec = self._record_return_decision(parent, question=q)
        self.return_log.create_return_request(parent, dec)

        child = self._confirmed_pkg(version=2, review_question=q)
        linked = self.return_log.link_child_package(
            child, parent_version=1, linked_at="2026-12-27T11:15:00Z"
        )
        self.assertEqual(linked["status"], "linked")
        self.assertEqual(linked["linked_at"], "2026-12-27T11:15:00Z")

        # Re-linking the exact same child is safe and idempotent
        again = self.return_log.link_child_package(
            deepcopy(child), parent_version=1, linked_at="2026-12-27T12:00:00Z"
        )
        self.assertEqual(again["linked_at"], "2026-12-27T11:15:00Z")

        # Linking a different child must fail
        different_child = deepcopy(child)
        different_child["ctx"]["report"]["root_cause"] = "Different root cause."
        with self.assertRaises(ReturnConflictError):
            self.return_log.link_child_package(different_child, parent_version=1)

    def test_rejects_mismatched_or_unsafe_child_package(self) -> None:
        q = "Which field name is in the contract?"
        parent = self._uncertain_pkg(version=1)
        dec = self._record_return_decision(parent, question=q)
        self.return_log.create_return_request(parent, dec)

        # Wrong version
        wrong_ver = self._confirmed_pkg(version=3, review_question=q)
        with self.assertRaises(ReturnValidationError):
            self.return_log.link_child_package(wrong_ver, parent_version=1)

        # Wrong question
        wrong_q = self._confirmed_pkg(version=2, review_question="Unrelated question")
        with self.assertRaises(ReturnValidationError):
            self.return_log.link_child_package(wrong_q, parent_version=1)

        # Unsafe applied=True
        unsafe = self._confirmed_pkg(version=2, review_question=q)
        unsafe["applied"] = True
        with self.assertRaises(ReturnValidationError):
            self.return_log.link_child_package(unsafe, parent_version=1)

        # Wrong run_id
        wrong_run = self._confirmed_pkg(version=2, review_question=q)
        wrong_run["ctx"]["run_id"] = "other-run"
        with self.assertRaises(ReturnValidationError):
            self.return_log.link_child_package(wrong_run, parent_version=1)

        # Optional read_only_enforced missing is allowed (not assumed required)
        without_ro = self._confirmed_pkg(version=2, review_question=q)
        del without_ro["ctx"]["report"]["read_only_enforced"]
        linked = self.return_log.link_child_package(without_ro, parent_version=1)
        self.assertEqual(linked["status"], "linked")

    def test_child_package_is_independently_reviewable_and_lineage_renders_escaped(self) -> None:
        malicious = '<script>alert("xss")</script>'
        q = f"Confirm contract {malicious}"
        parent = self._uncertain_pkg(version=1)
        dec = self._record_return_decision(parent, question=q)
        self.return_log.create_return_request(parent, dec)

        # Pending lineage page before child exists
        pending_html = render_versioned_review_page_html(
            parent, self.decision_log, self.return_log
        )
        self.assertIn("Awaiting new read-only investigation", pending_html)
        self.assertNotIn("<script>alert(", pending_html)
        self.assertIn(html.escape(q, quote=True), pending_html)

        # Link child and review child independently
        child = self._confirmed_pkg(version=2, review_question=q)
        child["ctx"]["report"]["evidence"][0]["payload"]["log_text"] = "Bearer [MASKED_SECRET]"
        self.return_log.link_child_package(child, parent_version=1)

        child_dec = self.decision_log.record_decision(
            child,
            decision="approve",
            reviewer="bob@example.com",
            reason="Verified contract.",
            current_version=2,
        )
        self.assertEqual(child_dec["package_version"], 2)

        lineage = self.return_log.get_lineage(
            "sample-uncertain", "sample-uncertain", decision_log=self.decision_log
        )
        self.assertEqual(len(lineage), 2)
        self.assertEqual(lineage[0]["decision"]["decision"], "request_more_investigation")
        self.assertEqual(lineage[0]["return_status"], "linked")
        self.assertEqual(lineage[1]["parent_version"], 1)
        self.assertEqual(lineage[1]["decision"]["decision"], "approve")

        child_html = render_versioned_review_page_html(
            child, self.decision_log, self.return_log
        )
        self.assertIn("Follow-up package v2", child_html)
        self.assertIn("Parent: <strong>v1</strong>", child_html)
        self.assertIn("Bearer [MASKED_SECRET]", child_html)
        self.assertIn("request_more_investigation", child_html)
        self.assertNotIn("<script>alert(", child_html)
