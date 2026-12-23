"""Unit tests for dashboard.report_loader using synthetic temporary fixtures.

All test data is created inside pytest temporary directories so real files in
output/ are never read for mutation or modified.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dashboard.report_loader import (  # noqa: E402
    DEFAULT_SCHEMA_PATH,
    HTML_SUFFIX,
    PACKAGE_SUFFIX,
    TRACE_SUFFIX,
    UNKNOWN_RUN_ID,
    IncidentArtifacts,
    IncidentBundle,
    TraceLoadResult,
    TraceRun,
    find_incident_artifacts,
    load_all_incidents,
    load_html_report,
    load_incident_bundle,
    load_report_json,
    load_schema,
    load_trace_jsonl,
    validate_report,
)


def make_synthetic_report(
    incident_id: str = "SYN-001",
    *,
    decision_status: str = "PENDING",
    include_blast_radius: bool = True,
) -> dict[str, Any]:
    """Build a minimal valid approval package matching schemas/approval_package.json."""
    report: dict[str, Any] = {
        "incident": {
            "id": incident_id,
            "real": True,
            "domain": "synthetic-test",
            "severity": "high",
            "severity_reason": "Synthetic test incident.",
            "first_component": "test-worker",
            "grouped_alerts": [],
        },
        "summary": {
            "what": "Synthetic symptom summary.",
            "why": "Synthetic explanation.",
            "change": "No change recorded.",
            "confidence": 0.5,
        },
        "timeline": [{"time": "2027-01-01T00:00:00Z", "event": "Alert fired"}],
        "rca": {
            "symptom": "Synthetic symptom.",
            "root_cause": "Insufficient evidence.",
            "causal_chain": [{"claim": "Initial claim", "evidence": ["E-000"]}],
            "missing_evidence": ["metrics"],
        },
        "hypotheses": [
            {
                "id": "H-1",
                "claim": "Synthetic hypothesis.",
                "status": "investigating",
                "evidence": ["E-000"],
            }
        ],
        "loops": [{"loop": 1, "reason": "initial", "tool_call_count": 1}],
        "remediation": {
            "type": "escalation",
            "target": "test-worker",
            "patch": "",
            "status": "PROPOSED_NOT_APPLIED",
            "risks": [],
            "impacted": [],
            "validation": [],
            "rollback": [],
        },
        "flags": {"injection_attempts": [], "masked_fields": 0},
        "decision": {"status": decision_status, "by": None, "comment": None},
    }
    if include_blast_radius:
        report["blast_radius"] = {"upstream": ["scheduler"], "downstream": ["dashboard"]}
    return report


def test_load_schema_default_repository_schema() -> None:
    schema, error = load_schema(DEFAULT_SCHEMA_PATH)
    assert error is None
    assert isinstance(schema, dict)
    assert schema.get("title") == "Self-Healing Approval Package"


def test_load_schema_missing_file(tmp_path: Path) -> None:
    schema, error = load_schema(tmp_path / "missing_schema.json")
    assert schema is None
    assert error is not None
    assert "not found" in error.lower()


def test_validate_report_valid_with_and_without_blast_radius() -> None:
    schema, error = load_schema()
    assert error is None
    assert validate_report(make_synthetic_report(include_blast_radius=True), schema) == []
    assert validate_report(make_synthetic_report(include_blast_radius=False), schema) == []


def test_validate_report_missing_required_fields() -> None:
    schema, error = load_schema()
    assert error is None
    report = make_synthetic_report()
    del report["rca"]
    del report["summary"]
    errors = validate_report(report, schema)
    assert any("'rca' is a required property" in msg for msg in errors)
    assert any("'summary' is a required property" in msg for msg in errors)


def test_validate_report_invalid_decision_status() -> None:
    schema, error = load_schema()
    assert error is None
    report = make_synthetic_report(decision_status="UNKNOWN_STATUS")
    errors = validate_report(report, schema)
    assert any("decision.status" in msg for msg in errors)


def test_validate_report_mixed_path_sorting_does_not_crash() -> None:
    schema = {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": {"type": "string"}},
        },
    }
    errors = validate_report({"items": [1, 2]}, schema)
    assert len(errors) == 2
    assert errors[0].startswith("items.0:")
    assert errors[1].startswith("items.1:")


def test_load_report_json_missing_file(tmp_path: Path) -> None:
    report, errors = load_report_json(tmp_path / f"NONE{PACKAGE_SUFFIX}")
    assert report is None
    assert len(errors) == 1
    assert "not found" in errors[0].lower()


def test_load_report_json_empty_file(tmp_path: Path) -> None:
    path = tmp_path / f"EMPTY{PACKAGE_SUFFIX}"
    path.write_text("   \n\t  ", encoding="utf-8")
    report, errors = load_report_json(path)
    assert report is None
    assert len(errors) == 1
    assert "empty" in errors[0].lower()


def test_load_report_json_malformed_json(tmp_path: Path) -> None:
    path = tmp_path / f"BAD{PACKAGE_SUFFIX}"
    path.write_text("{not valid json", encoding="utf-8")
    report, errors = load_report_json(path)
    assert report is None
    assert len(errors) == 1
    assert "malformed json" in errors[0].lower()


def test_load_report_json_non_object_input(tmp_path: Path) -> None:
    path = tmp_path / f"LIST{PACKAGE_SUFFIX}"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    report, errors = load_report_json(path)
    assert report is None
    assert len(errors) == 1
    assert "json object" in errors[0].lower()


def test_load_trace_jsonl_missing_file(tmp_path: Path) -> None:
    result = load_trace_jsonl(tmp_path / f"MISSING{TRACE_SUFFIX}")
    assert isinstance(result, TraceLoadResult)
    assert result.exists is False
    assert result.runs == {}
    assert result.total_records == 0
    assert any("not found" in w.lower() for w in result.warnings)


def test_load_trace_jsonl_skips_malformed_lines(tmp_path: Path) -> None:
    path = tmp_path / f"SYN-001{TRACE_SUFFIX}"
    path.write_text(
        "\n".join(
            [
                json.dumps({"run_id": "run-1", "step": "ingest", "timestamp": 100.0}),
                "{broken line",
                '["not", "an", "object"]',
                "",
                json.dumps({"run_id": "run-1", "step": "package", "timestamp": 104.5}),
            ]
        ),
        encoding="utf-8",
    )
    result = load_trace_jsonl(path)
    assert result.exists is True
    assert result.total_records == 2
    assert len(result.malformed_lines) == 2
    assert [item["line_number"] for item in result.malformed_lines] == [2, 3]
    assert any("skipped 2 malformed" in w.lower() for w in result.warnings)


def test_load_trace_jsonl_multiple_run_ids_and_unknown_run(tmp_path: Path) -> None:
    path = tmp_path / f"SYN-002{TRACE_SUFFIX}"
    path.write_text(
        "\n".join(
            [
                json.dumps({"run_id": "run-A", "step": "ingest", "timestamp": 10.0}),
                json.dumps({"run_id": "run-B", "step": "ingest", "timestamp": 50.0}),
                json.dumps({"run_id": "run-A", "step": "package", "timestamp": 12.0}),
                json.dumps({"step": "orphan", "timestamp": 5.0}),
                json.dumps({"run_id": "", "step": "blank_id", "timestamp": 6.0}),
            ]
        ),
        encoding="utf-8",
    )
    result = load_trace_jsonl(path)
    assert set(result.runs.keys()) == {"run-A", "run-B", UNKNOWN_RUN_ID}
    assert isinstance(result.runs["run-A"], TraceRun)
    assert len(result.runs["run-A"].records) == 2
    assert len(result.runs["run-B"].records) == 1
    assert len(result.runs[UNKNOWN_RUN_ID].records) == 2
    assert any(UNKNOWN_RUN_ID in w for w in result.warnings)


def test_load_trace_jsonl_timestamp_ordering_and_duration(tmp_path: Path) -> None:
    path = tmp_path / f"SYN-003{TRACE_SUFFIX}"
    path.write_text(
        "\n".join(
            [
                json.dumps({"run_id": "run-1", "step": "package", "timestamp": 205.5}),
                json.dumps({"run_id": "run-1", "step": "ingest", "timestamp": 200.0}),
                json.dumps({"run_id": "run-1", "step": "triage", "timestamp": 201.25}),
            ]
        ),
        encoding="utf-8",
    )
    result = load_trace_jsonl(path)
    run = result.runs["run-1"]
    assert run.steps == ["ingest", "triage", "package"]
    assert run.started_at == 200.0
    assert run.ended_at == 205.5
    assert run.duration_seconds == pytest.approx(5.5)


def test_load_trace_jsonl_ignores_invalid_timestamps(tmp_path: Path) -> None:
    path = tmp_path / f"SYN-004{TRACE_SUFFIX}"
    path.write_text(
        "\n".join(
            [
                '{"run_id": "r1", "step": "start", "timestamp": 10.0}',
                '{"run_id": "r1", "step": "nan", "timestamp": NaN}',
                '{"run_id": "r1", "step": "inf", "timestamp": Infinity}',
                '{"run_id": "r1", "step": "ninf", "timestamp": -Infinity}',
                '{"run_id": "r1", "step": "bool", "timestamp": true}',
                '{"run_id": "r1", "step": "str", "timestamp": "15.0"}',
                '{"run_id": "r1", "step": "end", "timestamp": 22.0}',
            ]
        ),
        encoding="utf-8",
    )
    result = load_trace_jsonl(path)
    run = result.runs["r1"]
    assert run.steps == ["start", "nan", "inf", "ninf", "bool", "str", "end"]
    assert run.started_at == 10.0
    assert run.ended_at == 22.0
    assert run.duration_seconds == pytest.approx(12.0)


def test_missing_html_report(tmp_path: Path) -> None:
    content, error = load_html_report(None)
    assert content is None
    assert error is not None

    content_missing, error_missing = load_html_report(tmp_path / f"NO{HTML_SUFFIX}")
    assert content_missing is None
    assert error_missing is not None
    assert "not found" in error_missing.lower()

    pkg_path = tmp_path / f"SYN-005{PACKAGE_SUFFIX}"
    pkg_path.write_text(json.dumps(make_synthetic_report("SYN-005")), encoding="utf-8")
    bundle = load_incident_bundle(pkg_path)
    assert isinstance(bundle, IncidentBundle)
    assert bundle.is_valid is True
    assert bundle.html_exists is False
    assert bundle.html_path is None
    assert any("html report not found" in w.lower() for w in bundle.warnings)


def test_find_incident_artifacts(tmp_path: Path) -> None:
    pkg = tmp_path / f"SYN-006{PACKAGE_SUFFIX}"
    html = tmp_path / f"SYN-006{HTML_SUFFIX}"
    trace = tmp_path / f"SYN-006{TRACE_SUFFIX}"
    pkg.write_text(json.dumps(make_synthetic_report("SYN-006")), encoding="utf-8")
    html.write_text("<html></html>", encoding="utf-8")
    trace.write_text("", encoding="utf-8")

    # Unrelated file should be ignored.
    (tmp_path / "notes.json").write_text("{}", encoding="utf-8")

    artifacts = find_incident_artifacts(tmp_path)
    assert len(artifacts) == 1
    assert isinstance(artifacts[0], IncidentArtifacts)
    assert artifacts[0].incident_id == "SYN-006"
    assert artifacts[0].package_path == pkg
    assert artifacts[0].html_path == html
    assert artifacts[0].trace_path == trace


def test_load_all_incidents_missing_output_dir(tmp_path: Path) -> None:
    bundles, warnings = load_all_incidents(tmp_path / "does_not_exist")
    assert bundles == []
    assert len(warnings) == 1
    assert "does not exist" in warnings[0].lower()


def test_incident_id_filename_mismatch_warning(tmp_path: Path) -> None:
    pkg = tmp_path / f"WRONG-PREFIX{PACKAGE_SUFFIX}"
    pkg.write_text(json.dumps(make_synthetic_report("ACTUAL-ID")), encoding="utf-8")
    bundle = load_incident_bundle(pkg)
    assert bundle.incident_id == "ACTUAL-ID"
    assert bundle.is_valid is True
    assert any("does not match" in w.lower() for w in bundle.warnings)


def test_duplicate_incident_ids_across_different_files(tmp_path: Path) -> None:
    first = tmp_path / f"FILE-A{PACKAGE_SUFFIX}"
    second = tmp_path / f"FILE-B{PACKAGE_SUFFIX}"
    first.write_text(json.dumps(make_synthetic_report("SHARED-ID")), encoding="utf-8")
    second.write_text(json.dumps(make_synthetic_report("SHARED-ID")), encoding="utf-8")

    bundles, warnings = load_all_incidents(tmp_path)
    assert warnings == []
    assert len(bundles) == 2
    assert {b.incident_id for b in bundles} == {"SHARED-ID"}
    assert {b.package_path for b in bundles} == {first, second}
    assert all(any("does not match" in w.lower() for w in b.warnings) for b in bundles)
