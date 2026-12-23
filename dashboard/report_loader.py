"""Read-only loader for approval package JSON reports, HTML reports, and JSONL traces.

This module is intentionally independent of Streamlit so it can be imported and
tested directly. All functions are read-only and never modify source files.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

PACKAGE_SUFFIX = "_approval_package.json"
HTML_SUFFIX = "_approval_package_report.html"
TRACE_SUFFIX = "_trace.jsonl"
DEFAULT_SCHEMA_PATH = (
    Path(__file__).resolve().parent.parent / "schemas" / "approval_package.json"
)
UNKNOWN_RUN_ID = "unknown_run"


@dataclass(frozen=True)
class TraceRun:
    """Grouped trace records for a single execution run_id."""

    run_id: str
    records: list[dict[str, Any]]
    started_at: float | None = None
    ended_at: float | None = None
    duration_seconds: float | None = None
    steps: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TraceLoadResult:
    """Parsed contents and diagnostics for a JSONL trace file."""

    path: Path | None
    exists: bool
    runs: dict[str, TraceRun] = field(default_factory=dict)
    total_records: int = 0
    malformed_lines: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class IncidentArtifacts:
    """File paths discovered for a single incident prefix."""

    incident_id: str
    package_path: Path
    html_path: Path | None
    trace_path: Path | None


@dataclass(frozen=True)
class IncidentBundle:
    """Loaded and validated read-only bundle for one incident."""

    incident_id: str
    package_path: Path
    html_path: Path | None
    trace_path: Path | None
    report: dict[str, Any] | None
    schema_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    trace: TraceLoadResult = field(
        default_factory=lambda: TraceLoadResult(path=None, exists=False)
    )
    html_exists: bool = False

    @property
    def is_valid(self) -> bool:
        """True when the JSON report parsed as a dict and passed schema validation."""
        return self.report is not None and not self.schema_errors


def _is_numeric_timestamp(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _format_schema_error(error: Any) -> str:
    path_parts = [str(part) for part in error.absolute_path]
    location = ".".join(path_parts) if path_parts else "<root>"
    return f"{location}: {error.message}"


def _derive_incident_id(package_path: Path) -> str:
    name = package_path.name
    if name.endswith(PACKAGE_SUFFIX):
        return name[: -len(PACKAGE_SUFFIX)]
    return package_path.stem


def load_schema(schema_path: Path | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """Load the JSON schema file safely without raising on read/parse errors."""
    target = Path(schema_path) if schema_path is not None else DEFAULT_SCHEMA_PATH
    if not target.exists():
        return None, f"Schema file not found: {target}"
    if not target.is_file():
        return None, f"Schema path is not a file: {target}"
    try:
        raw = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"Failed to read schema file {target}: {exc}"
    if not raw.strip():
        return None, f"Schema file is empty: {target}"
    try:
        schema = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"Schema file is not valid JSON ({target}): {exc}"
    if not isinstance(schema, dict):
        return None, f"Schema file must contain a JSON object: {target}"
    return schema, None


def validate_report(report: Any, schema: dict[str, Any] | None) -> list[str]:
    """Validate a parsed approval package against the JSON schema.

    Returns a list of human-readable validation error strings.
    """
    if not isinstance(report, dict):
        return ["Report root must be a JSON object."]
    if schema is None:
        return ["Schema unavailable; validation could not be completed."]
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        return [f"Invalid schema definition: {exc.message}"]
    validator = Draft202012Validator(schema)
    errors = sorted(
        validator.iter_errors(report),
        key=lambda err: [str(part) for part in err.absolute_path],
    )
    return [_format_schema_error(err) for err in errors]


def load_report_json(package_path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """Read and parse a single approval package JSON file read-only."""
    path = Path(package_path)
    if not path.exists():
        return None, [f"Report file not found: {path}"]
    if not path.is_file():
        return None, [f"Report path is not a file: {path}"]
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"Failed to read report file {path}: {exc}"]
    if not raw.strip():
        return None, [f"Report file is empty: {path}"]
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, [f"Malformed JSON in {path} (line {exc.lineno}, col {exc.colno}): {exc.msg}"]
    if not isinstance(data, dict):
        return None, [f"Report file must contain a JSON object, got {type(data).__name__}: {path}"]
    return data, []


def load_trace_jsonl(trace_path: Path | None) -> TraceLoadResult:
    """Parse a JSONL trace file, skip malformed lines safely, and group records by run_id."""
    if trace_path is None:
        return TraceLoadResult(
            path=None,
            exists=False,
            warnings=["No matching trace file found."],
        )
    path = Path(trace_path)
    if not path.exists():
        return TraceLoadResult(
            path=path,
            exists=False,
            warnings=[f"Trace file not found: {path}"],
        )
    if not path.is_file():
        return TraceLoadResult(
            path=path,
            exists=False,
            warnings=[f"Trace path is not a file: {path}"],
        )

    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return TraceLoadResult(
            path=path,
            exists=True,
            warnings=[f"Failed to read trace file {path}: {exc}"],
        )

    if not raw.strip():
        return TraceLoadResult(
            path=path,
            exists=True,
            warnings=[f"Trace file is empty: {path}"],
        )

    grouped: dict[str, list[dict[str, Any]]] = {}
    malformed_lines: list[dict[str, Any]] = []
    warnings: list[str] = []
    total_records = 0

    for line_number, line in enumerate(raw.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            record = json.loads(stripped)
        except json.JSONDecodeError as exc:
            malformed_lines.append({"line_number": line_number, "error": exc.msg})
            continue
        if not isinstance(record, dict):
            malformed_lines.append(
                {
                    "line_number": line_number,
                    "error": f"Expected JSON object, got {type(record).__name__}",
                }
            )
            continue

        run_id_raw = record.get("run_id")
        run_id = str(run_id_raw).strip() if run_id_raw not in (None, "") else UNKNOWN_RUN_ID
        grouped.setdefault(run_id, []).append(record)
        total_records += 1

    runs: dict[str, TraceRun] = {}
    for run_id, records in grouped.items():
        # Preserve original order for records lacking numeric timestamps.
        if all(_is_numeric_timestamp(rec.get("timestamp")) for rec in records):
            ordered = sorted(records, key=lambda rec: float(rec["timestamp"]))
        else:
            ordered = list(records)

        timestamps = [
            float(rec["timestamp"])
            for rec in ordered
            if _is_numeric_timestamp(rec.get("timestamp"))
        ]
        started_at = min(timestamps) if timestamps else None
        ended_at = max(timestamps) if timestamps else None
        duration_seconds = (
            max(0.0, ended_at - started_at)
            if started_at is not None and ended_at is not None and len(timestamps) >= 2
            else None
        )
        steps = [str(rec["step"]) for rec in ordered if rec.get("step") not in (None, "")]
        runs[run_id] = TraceRun(
            run_id=run_id,
            records=ordered,
            started_at=started_at,
            ended_at=ended_at,
            duration_seconds=duration_seconds,
            steps=steps,
        )

    if malformed_lines:
        warnings.append(
            f"Skipped {len(malformed_lines)} malformed line(s) in trace file {path.name}."
        )
    if UNKNOWN_RUN_ID in runs:
        warnings.append(
            "One or more trace records are missing a 'run_id' and were grouped under 'unknown_run'."
        )

    return TraceLoadResult(
        path=path,
        exists=True,
        runs=runs,
        total_records=total_records,
        malformed_lines=malformed_lines,
        warnings=warnings,
    )


def find_incident_artifacts(output_dir: Path) -> list[IncidentArtifacts]:
    """Discover all approval package JSON files and pair them with matching HTML and trace files."""
    base = Path(output_dir)
    if not base.exists() or not base.is_dir():
        return []

    artifacts: list[IncidentArtifacts] = []
    for package_path in sorted(base.glob(f"*{PACKAGE_SUFFIX}")):
        if not package_path.is_file():
            continue
        incident_id = _derive_incident_id(package_path)
        html_candidate = base / f"{incident_id}{HTML_SUFFIX}"
        trace_candidate = base / f"{incident_id}{TRACE_SUFFIX}"
        artifacts.append(
            IncidentArtifacts(
                incident_id=incident_id,
                package_path=package_path,
                html_path=html_candidate if html_candidate.is_file() else None,
                trace_path=trace_candidate if trace_candidate.is_file() else None,
            )
        )
    return artifacts


def load_html_report(html_path: Path | None) -> tuple[str | None, str | None]:
    """Read an HTML review report safely without modifying it."""
    if html_path is None:
        return None, "No matching HTML report file found."
    path = Path(html_path)
    if not path.exists():
        return None, f"HTML report file not found: {path}"
    if not path.is_file():
        return None, f"HTML report path is not a file: {path}"
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"Failed to read HTML report {path}: {exc}"
    if not content.strip():
        return None, f"HTML report file is empty: {path}"
    return content, None


def load_incident_bundle(
    package_path: Path,
    schema_path: Path | None = None,
    *,
    schema: dict[str, Any] | None = None,
) -> IncidentBundle:
    """Load a single incident's JSON report, schema validation result, trace, and HTML metadata."""
    path = Path(package_path)
    incident_id = _derive_incident_id(path)
    warnings: list[str] = []

    report, report_errors = load_report_json(path)
    warnings.extend(report_errors)

    schema_errors: list[str] = []
    if report is not None:
        active_schema = schema
        if active_schema is None:
            active_schema, schema_load_error = load_schema(schema_path)
            if schema_load_error:
                warnings.append(schema_load_error)
        if active_schema is not None:
            schema_errors = validate_report(report, active_schema)

        reported_id = None
        incident_section = report.get("incident")
        if isinstance(incident_section, dict):
            reported_id = incident_section.get("id")
        if reported_id not in (None, ""):
            if str(reported_id) != incident_id:
                warnings.append(
                    f"Filename prefix '{incident_id}' does not match report incident.id '{reported_id}'."
                )
            incident_id = str(reported_id)

    parent = path.parent
    file_prefix = _derive_incident_id(path)
    html_candidate = parent / f"{file_prefix}{HTML_SUFFIX}"
    trace_candidate = parent / f"{file_prefix}{TRACE_SUFFIX}"
    html_path = html_candidate if html_candidate.is_file() else None
    trace_path = trace_candidate if trace_candidate.is_file() else None

    if html_path is None:
        warnings.append(f"Matching HTML report not found for '{file_prefix}'.")

    trace = load_trace_jsonl(trace_path)
    warnings.extend(trace.warnings)

    return IncidentBundle(
        incident_id=incident_id,
        package_path=path,
        html_path=html_path,
        trace_path=trace_path,
        report=report,
        schema_errors=schema_errors,
        warnings=warnings,
        trace=trace,
        html_exists=html_path is not None,
    )


def load_all_incidents(
    output_dir: Path,
    schema_path: Path | None = None,
) -> tuple[list[IncidentBundle], list[str]]:
    """Load all incident bundles found in output_dir read-only."""
    base = Path(output_dir)
    warnings: list[str] = []
    if not base.exists():
        return [], [f"Output directory does not exist: {base}"]
    if not base.is_dir():
        return [], [f"Output path is not a directory: {base}"]

    artifacts = find_incident_artifacts(base)
    if not artifacts:
        return [], [f"No '*{PACKAGE_SUFFIX}' reports found in {base}."]

    schema, schema_error = load_schema(schema_path)
    if schema_error:
        warnings.append(schema_error)

    bundles = [
        load_incident_bundle(item.package_path, schema_path=schema_path, schema=schema)
        for item in artifacts
    ]
    return bundles, warnings
