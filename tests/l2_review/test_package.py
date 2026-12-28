"""Independent unit tests for level2.review.package.

Uses self-contained synthetic fixtures derived from the Level 2 handoff
examples so tests run without importing Person 01, 02, or 03 modules.
"""

from __future__ import annotations

from copy import deepcopy
import unittest

from level2.review import package


def _make_confirmed() -> dict:
    signal = {
        "run_id": "sample-confirmed",
        "signal": "task_failure",
        "task": "transform",
        "timestamp": "2026-01-01T00:00:00Z",
    }
    return {
        "ctx": {
            "incident_id": "sample-confirmed",
            "run_id": "sample-confirmed",
            "signal": deepcopy(signal),
            "report": {
                "incident_id": "sample-confirmed",
                "run_id": "sample-confirmed",
                "signal": deepcopy(signal),
                "status": "confirmed",
                "root_cause": "Both records show that the input still has amount. The deployed lookup requested total.",
                "confidence": 0.9,
                "severity": "low",
                "evidence": [
                    {
                        "evidence_id": "e1",
                        "run_id": "sample-confirmed",
                        "source": "prefect_logs",
                        "payload": {"status": "failed", "log_text": "Missing field total"},
                    },
                    {
                        "evidence_id": "e2",
                        "run_id": "sample-confirmed",
                        "source": "raw_api_response",
                        "payload": {"http_status": 200, "body": {"amount": 42}},
                    },
                    {
                        "evidence_id": "e3",
                        "run_id": "sample-confirmed",
                        "source": "code_location",
                        "payload": {
                            "path": "transform.py",
                            "line": 7,
                            "previous_path": ["amount"],
                            "requested_path": ["total"],
                        },
                    },
                ],
                "read_only_enforced": True,
                "applied": False,
                "missing_evidence": [],
                "rca": {
                    "causal_chain": [
                        {
                            "description": "Both records show that the input still has amount. The deployed lookup requested total.",
                            "evidence_ids": ["e1", "e2", "e3"],
                        }
                    ]
                },
                "environment": "example",
            },
            "version": 1,
            "review_question": None,
        },
        "impact": {
            "timeline": ["2026-01-01T00:00:00Z Transform checked"],
            "upstream": ["orders"],
            "downstream": [],
            "affected": [
                {"component": "transform", "status": "observed", "evidence_ids": ["e1"]}
            ],
            "missing": [],
            "evidence_ids": ["e1", "e2", "e3"],
        },
        "advice": {
            "action": "propose change",
            "target": "transform.py:7",
            "proposal": "Read amount instead of total.",
            "rationale": "Both records show that the input still has amount. The deployed lookup requested total.",
            "risks": ["Verify the field units before changing the mapping."],
            "impact": ["Order totals may be delayed."],
            "validation": ["Compare the output with the source order."],
            "rollback": "Restore the prior mapping if totals differ.",
            "evidence_ids": ["e1", "e2", "e3"],
            "applied": False,
        },
        "version": 1,
        "approval_status": "pending_review",
        "applied": False,
    }


def _make_uncertain() -> dict:
    signal = {
        "run_id": "sample-uncertain",
        "signal": "task_failure",
        "task": "transform",
        "timestamp": "2026-01-01T00:00:00Z",
    }
    return {
        "ctx": {
            "incident_id": "sample-uncertain",
            "run_id": "sample-uncertain",
            "signal": deepcopy(signal),
            "report": {
                "incident_id": "sample-uncertain",
                "run_id": "sample-uncertain",
                "signal": deepcopy(signal),
                "status": "uncertain",
                "root_cause": "The input is missing amount. The agreed field name has not been established.",
                "confidence": 0.4,
                "severity": "low",
                "evidence": [
                    {
                        "evidence_id": "e1",
                        "run_id": "sample-uncertain",
                        "source": "prefect_logs",
                        "payload": {"status": "failed", "log_text": "Missing field amount"},
                    },
                    {
                        "evidence_id": "e2",
                        "run_id": "sample-uncertain",
                        "source": "raw_api_response",
                        "payload": {"http_status": 200, "body": {"total": 42}},
                    },
                ],
                "read_only_enforced": True,
                "applied": False,
                "missing_evidence": ["Current input contract"],
                "rca": {
                    "causal_chain": [
                        {
                            "description": "The input is missing amount. The agreed field name has not been established.",
                            "evidence_ids": ["e1", "e2"],
                        }
                    ]
                },
                "environment": "example",
            },
            "version": 1,
            "review_question": None,
        },
        "impact": {
            "timeline": ["2026-01-01T00:00:00Z Transform checked"],
            "upstream": ["orders"],
            "downstream": [],
            "affected": [
                {"component": "transform", "status": "observed", "evidence_ids": ["e1"]}
            ],
            "missing": ["Current input contract"],
            "evidence_ids": ["e1", "e2"],
        },
        "advice": {
            "action": "request evidence",
            "target": None,
            "proposal": None,
            "rationale": "The input is missing amount. The agreed field name has not been established.",
            "risks": [],
            "impact": ["Order totals may be delayed."],
            "validation": ["Compare the output with the source order."],
            "rollback": "No change proposed.",
            "evidence_ids": ["e1", "e2"],
            "applied": False,
        },
        "version": 1,
        "approval_status": "pending_review",
        "applied": False,
    }


def _make_false_alarm() -> dict:
    signal = {
        "run_id": "sample-false_alarm",
        "signal": "task_failure",
        "task": "transform",
        "timestamp": "2026-01-01T00:00:00Z",
    }
    return {
        "ctx": {
            "incident_id": "sample-false_alarm",
            "run_id": "sample-false_alarm",
            "signal": deepcopy(signal),
            "report": {
                "incident_id": "sample-false_alarm",
                "run_id": "sample-false_alarm",
                "signal": deepcopy(signal),
                "status": "false_alarm",
                "root_cause": "The retry completed successfully and the expected record was loaded.",
                "confidence": 0.9,
                "severity": "low",
                "evidence": [
                    {
                        "evidence_id": "e1",
                        "run_id": "sample-false_alarm",
                        "source": "prefect_logs",
                        "payload": {"status": "success", "log_text": "Retry completed"},
                    },
                    {
                        "evidence_id": "e2",
                        "run_id": "sample-false_alarm",
                        "source": "raw_api_response",
                        "payload": {"http_status": 200, "body": {"amount": 42}},
                    },
                ],
                "read_only_enforced": True,
                "applied": False,
                "missing_evidence": [],
                "rca": {
                    "causal_chain": [
                        {
                            "description": "The retry completed successfully and the expected record was loaded.",
                            "evidence_ids": ["e1", "e2"],
                        }
                    ]
                },
                "environment": "example",
            },
            "version": 1,
            "review_question": None,
        },
        "impact": {
            "timeline": ["2026-01-01T00:00:00Z Transform checked"],
            "upstream": ["orders"],
            "downstream": [],
            "affected": [],
            "missing": [],
            "evidence_ids": ["e1", "e2"],
        },
        "advice": {
            "action": "no change",
            "target": None,
            "proposal": None,
            "rationale": "The retry completed successfully and the expected record was loaded.",
            "risks": [],
            "impact": [],
            "validation": ["Compare the output with the source order."],
            "rollback": "No change proposed.",
            "evidence_ids": ["e1", "e2"],
            "applied": False,
        },
        "version": 1,
        "approval_status": "not_required_false_alarm",
        "applied": False,
    }


class TestReviewPackage(unittest.TestCase):
    def test_confirmed_uncertain_and_false_alarm_match_contract(self) -> None:
        for expected in (_make_confirmed(), _make_uncertain(), _make_false_alarm()):
            result = package(expected["ctx"], expected["impact"], expected["advice"])
            self.assertEqual(
                set(result.keys()),
                {"ctx", "impact", "advice", "version", "approval_status", "applied"},
            )
            self.assertEqual(result, expected)
            self.assertIs(result["applied"], False)

    def test_inconclusive_incident_requires_pending_review(self) -> None:
        data = _make_uncertain()
        data["ctx"]["report"]["status"] = "inconclusive"
        result = package(data["ctx"], data["impact"], data["advice"])
        self.assertEqual(result["approval_status"], "pending_review")
        self.assertIs(result["applied"], False)

    def test_version_greater_than_one_and_review_question_preserved(self) -> None:
        data = _make_uncertain()
        data["ctx"]["version"] = 2
        data["ctx"]["review_question"] = "Which field is documented in the contract?"
        result = package(data["ctx"], data["impact"], data["advice"])
        self.assertEqual(result["version"], 2)
        self.assertEqual(
            result["ctx"]["review_question"],
            "Which field is documented in the contract?",
        )

    def test_preserves_extra_allowed_fields(self) -> None:
        data = _make_confirmed()
        data["ctx"]["extra_meta"] = {"source": "custom"}
        data["ctx"]["report"]["git_attribution"] = {"commit": "abc123"}
        data["impact"]["notes"] = "additional detail"
        data["advice"]["reassessment_minutes"] = 15

        result = package(data["ctx"], data["impact"], data["advice"])
        self.assertEqual(result["ctx"]["extra_meta"], {"source": "custom"})
        self.assertEqual(result["ctx"]["report"]["git_attribution"], {"commit": "abc123"})
        self.assertEqual(result["impact"]["notes"], "additional detail")
        self.assertEqual(result["advice"]["reassessment_minutes"], 15)

    def test_inputs_are_deep_copied_and_not_mutated(self) -> None:
        data = _make_confirmed()
        ctx, impact, advice = data["ctx"], data["impact"], data["advice"]
        ctx_snap = deepcopy(ctx)
        impact_snap = deepcopy(impact)
        advice_snap = deepcopy(advice)

        result = package(ctx, impact, advice)
        result["ctx"]["report"]["status"] = "false_alarm"
        result["ctx"]["report"]["evidence"][0]["payload"]["log_text"] = "mutated"
        result["impact"]["upstream"].append("mutated")
        result["advice"]["risks"].append("mutated")

        self.assertEqual(ctx, ctx_snap)
        self.assertEqual(impact, impact_snap)
        self.assertEqual(advice, advice_snap)

    def test_rejects_missing_required_fields_and_bad_types(self) -> None:
        cases = [
            ("ctx", "version"),
            ("ctx", "report"),
            ("impact", "affected"),
            ("advice", "rollback"),
        ]
        for section, key in cases:
            with self.subTest(section=section, key=key):
                data = _make_confirmed()
                del data[section][key]
                with self.assertRaises(ValueError):
                    package(data["ctx"], data["impact"], data["advice"])

        # Non-dict input
        data = _make_confirmed()
        with self.assertRaises(ValueError):
            package(None, data["impact"], data["advice"])  # type: ignore[arg-type]

        # Boolean or zero version
        for bad_version in (True, 0, -1, "1"):
            with self.subTest(bad_version=bad_version):
                data = _make_confirmed()
                data["ctx"]["version"] = bad_version
                with self.assertRaises(ValueError):
                    package(data["ctx"], data["impact"], data["advice"])

    def test_rejects_mismatched_ids_and_signals(self) -> None:
        data = _make_confirmed()
        data["ctx"]["incident_id"] = "other-id"
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        data = _make_confirmed()
        data["ctx"]["run_id"] = "other-run"
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        data = _make_confirmed()
        data["ctx"]["signal"]["signal"] = "different_signal"
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

    def test_rejects_invalid_report_status_and_safety_flags(self) -> None:
        data = _make_confirmed()
        data["ctx"]["report"]["status"] = "approved"
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        data = _make_confirmed()
        data["ctx"]["report"]["applied"] = True
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        data = _make_confirmed()
        data["ctx"]["report"]["read_only_enforced"] = False
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

    def test_rejects_unknown_or_duplicate_evidence_ids(self) -> None:
        data = _make_confirmed()
        data["impact"]["evidence_ids"] = ["unknown"]
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        data = _make_confirmed()
        data["advice"]["evidence_ids"] = ["e99"]
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        data = _make_confirmed()
        data["ctx"]["report"]["evidence"].append(
            {"evidence_id": "e1", "source": "dup", "payload": {}}
        )
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        # Unknown evidence ID in rca.causal_chain
        data = _make_confirmed()
        data["ctx"]["report"]["rca"]["causal_chain"][0]["evidence_ids"] = ["e404"]
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        # Unknown evidence ID in impact.affected
        data = _make_confirmed()
        data["impact"]["affected"][0]["evidence_ids"] = ["e404"]
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

    def test_rejects_invalid_causal_chain_type(self) -> None:
        for bad_chain in (None, "not-a-list", {}):
            with self.subTest(bad_chain=bad_chain):
                data = _make_confirmed()
                data["ctx"]["report"]["rca"]["causal_chain"] = bad_chain
                with self.assertRaises(ValueError):
                    package(data["ctx"], data["impact"], data["advice"])

    def test_rejects_whitespace_review_question_bad_impact_status_and_advice_lists(self) -> None:
        data = _make_confirmed()
        data["ctx"]["review_question"] = "   "
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        data = _make_confirmed()
        data["impact"]["affected"][0]["status"] = "unknown"
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        for key in ("risks", "impact", "validation"):
            for bad_entry in (123, "   "):
                with self.subTest(key=key, bad_entry=bad_entry):
                    data = _make_confirmed()
                    data["advice"][key] = [bad_entry]
                    with self.assertRaises(ValueError):
                        package(data["ctx"], data["impact"], data["advice"])

    def test_observed_impact_requires_evidence_possible_does_not(self) -> None:
        data = _make_confirmed()
        data["impact"]["affected"] = [
            {"component": "downstream-svc", "status": "possible", "evidence_ids": []}
        ]
        result = package(data["ctx"], data["impact"], data["advice"])
        self.assertEqual(result["approval_status"], "pending_review")

        data_bad = _make_confirmed()
        data_bad["impact"]["affected"] = [
            {"component": "transform", "status": "observed", "evidence_ids": []}
        ]
        with self.assertRaises(ValueError):
            package(data_bad["ctx"], data_bad["impact"], data_bad["advice"])

    def test_rejects_advice_applied_true_and_false_alarm_proposal(self) -> None:
        data = _make_confirmed()
        data["advice"]["applied"] = True
        with self.assertRaises(ValueError):
            package(data["ctx"], data["impact"], data["advice"])

        fa = _make_false_alarm()
        fa["advice"] = _make_confirmed()["advice"]
        fa["advice"]["evidence_ids"] = ["e1"]
        with self.assertRaises(ValueError):
            package(fa["ctx"], fa["impact"], fa["advice"])

        missing_target = _make_confirmed()
        missing_target["advice"]["target"] = None
        with self.assertRaises(ValueError):
            package(
                missing_target["ctx"],
                missing_target["impact"],
                missing_target["advice"],
            )

        missing_ev = _make_confirmed()
        missing_ev["advice"]["evidence_ids"] = []
        with self.assertRaises(ValueError):
            package(missing_ev["ctx"], missing_ev["impact"], missing_ev["advice"])

    def test_rejects_nan_and_infinity(self) -> None:
        for bad_float in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad_float=bad_float):
                data = _make_confirmed()
                data["ctx"]["report"]["confidence"] = bad_float
                with self.assertRaises(ValueError):
                    package(data["ctx"], data["impact"], data["advice"])
