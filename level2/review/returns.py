"""Person 04 Level 2 return-for-investigation metadata and lineage log.

Manages parent-child package links and read-only handoff records when a
reviewer selects `request_more_investigation`. Reuses the same SQLite database
path as ReviewDecisionLog in a separate table. Never executes follow-up
investigations, never mutates approval packages, and never modifies decisions.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import sqlite3
from typing import Any
from uuid import uuid4

from level2.review.decisions import ReviewDecisionLog, render_review_page_html

_CREATE_RETURNS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS review_returns (
    return_id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    parent_version INTEGER NOT NULL CHECK (parent_version >= 1),
    parent_decision_id TEXT NOT NULL UNIQUE,
    child_version INTEGER NOT NULL CHECK (child_version > parent_version),
    review_question TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('awaiting_investigation', 'linked')),
    linked_at TEXT,
    linked_child_digest TEXT,
    UNIQUE (incident_id, run_id, parent_version),
    UNIQUE (incident_id, run_id, child_version)
);
"""


class ReturnValidationError(ValueError):
    """Raised when a return request or child package fails validation."""


class ReturnConflictError(ReturnValidationError):
    """Raised on duplicate/conflicting return reservations or illegal state transitions."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _require_non_empty(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReturnValidationError(f"{field_name} is required and must be a non-empty string.")
    return value.strip()


def _extract_package_identity(package: dict[str, Any]) -> tuple[str, str, int]:
    if not isinstance(package, dict):
        raise ReturnValidationError("Package must be a JSON object.")
    ctx = package.get("ctx")
    if not isinstance(ctx, dict):
        raise ReturnValidationError("Package is missing a valid 'ctx' object.")
    incident_id = _require_non_empty(ctx.get("incident_id"), "ctx.incident_id")
    run_id = _require_non_empty(ctx.get("run_id"), "ctx.run_id")
    version = package.get("version")
    if type(version) is not int or version < 1:
        raise ReturnValidationError("package.version must be a positive integer.")
    if type(ctx.get("version")) is not int or ctx["version"] != version:
        raise ReturnValidationError("package.version must match ctx.version.")
    return incident_id, run_id, version


def _package_digest(package: dict[str, Any]) -> str:
    try:
        encoded = json.dumps(package, sort_keys=True, ensure_ascii=False, allow_nan=False).encode(
            "utf-8"
        )
    except (TypeError, ValueError) as exc:
        raise ReturnValidationError(f"Package must be JSON-serializable: {exc}") from exc
    return hashlib.sha256(encoded).hexdigest()


class ReviewReturnLog:
    """SQLite store for return-for-investigation metadata sharing ReviewDecisionLog's DB path."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute(_CREATE_RETURNS_TABLE_SQL)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "return_id": row["return_id"],
            "incident_id": row["incident_id"],
            "run_id": row["run_id"],
            "parent_version": row["parent_version"],
            "parent_decision_id": row["parent_decision_id"],
            "child_version": row["child_version"],
            "review_question": row["review_question"],
            "requested_by": row["requested_by"],
            "requested_at": row["requested_at"],
            "status": row["status"],
            "linked_at": row["linked_at"],
        }

    def create_return_request(
        self,
        package: dict[str, Any],
        decision_record: dict[str, Any],
        *,
        child_version: int | None = None,
    ) -> dict[str, Any]:
        """Reserve a child package version for a `request_more_investigation` decision.

        Safe for retry/recovery: if a return already exists for the exact same
        `parent_decision_id` and fields, returns it without creating a duplicate.
        """
        incident_id, run_id, parent_version = _extract_package_identity(package)
        if not isinstance(decision_record, dict):
            raise ReturnValidationError("decision_record must be a JSON object.")
        if decision_record.get("decision") != "request_more_investigation":
            raise ReturnValidationError(
                "Return requests can only be created from a 'request_more_investigation' decision."
            )

        decision_id = _require_non_empty(decision_record.get("decision_id"), "decision_id")
        dec_incident = _require_non_empty(decision_record.get("incident_id"), "decision.incident_id")
        dec_run = _require_non_empty(decision_record.get("run_id"), "decision.run_id")
        dec_version = decision_record.get("package_version")
        if dec_incident != incident_id or dec_run != run_id:
            raise ReturnValidationError("Decision incident_id/run_id must match parent package.")
        if type(dec_version) is not int or dec_version != parent_version:
            raise ReturnValidationError("Decision package_version must match parent package version.")

        review_question = _require_non_empty(
            decision_record.get("review_question"), "decision.review_question"
        )
        requested_by = _require_non_empty(decision_record.get("reviewer"), "decision.reviewer")
        requested_at = _require_non_empty(decision_record.get("timestamp"), "decision.timestamp")

        if child_version is not None:
            if type(child_version) is not int or child_version <= parent_version:
                raise ReturnValidationError(
                    "child_version must be an integer greater than parent_version."
                )

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")

            # Idempotent recovery for retry when decision succeeded earlier but return creation failed.
            by_decision = conn.execute(
                "SELECT * FROM review_returns WHERE parent_decision_id = ?",
                (decision_id,),
            ).fetchone()
            if by_decision is not None:
                if (
                    by_decision["incident_id"] != incident_id
                    or by_decision["run_id"] != run_id
                    or by_decision["parent_version"] != parent_version
                    or by_decision["review_question"] != review_question
                    or (child_version is not None and by_decision["child_version"] != child_version)
                ):
                    raise ReturnConflictError(
                        f"Conflicting return already exists for decision {decision_id}."
                    )
                conn.execute("COMMIT")
                return self._row_to_dict(by_decision)

            # Reject duplicate reservation for the same parent version.
            by_parent = conn.execute(
                """
                SELECT * FROM review_returns
                WHERE incident_id = ? AND run_id = ? AND parent_version = ?
                """,
                (incident_id, run_id, parent_version),
            ).fetchone()
            if by_parent is not None:
                raise ReturnConflictError(
                    f"Return already exists for {incident_id}/{run_id} v{parent_version}."
                )

            if child_version is None:
                max_row = conn.execute(
                    """
                    SELECT MAX(child_version) AS max_child
                    FROM review_returns
                    WHERE incident_id = ? AND run_id = ?
                    """,
                    (incident_id, run_id),
                ).fetchone()
                max_child = max_row["max_child"] if max_row is not None else None
                reserved_child = max(parent_version + 1, (max_child + 1) if max_child is not None else 0)
            else:
                reserved_child = child_version

            collision = conn.execute(
                """
                SELECT return_id FROM review_returns
                WHERE incident_id = ? AND run_id = ? AND child_version = ?
                """,
                (incident_id, run_id, reserved_child),
            ).fetchone()
            if collision is not None:
                raise ReturnConflictError(
                    f"Child version v{reserved_child} is already reserved for {incident_id}/{run_id}."
                )

            return_id = str(uuid4())
            conn.execute(
                """
                INSERT INTO review_returns (
                    return_id, incident_id, run_id, parent_version,
                    parent_decision_id, child_version, review_question,
                    requested_by, requested_at, status, linked_at, linked_child_digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'awaiting_investigation', NULL, NULL)
                """,
                (
                    return_id,
                    incident_id,
                    run_id,
                    parent_version,
                    decision_id,
                    reserved_child,
                    review_question,
                    requested_by,
                    requested_at,
                ),
            )
            row = conn.execute(
                "SELECT * FROM review_returns WHERE return_id = ?",
                (return_id,),
            ).fetchone()
            conn.execute("COMMIT")
            return self._row_to_dict(row)
        except sqlite3.IntegrityError as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise ReturnConflictError(
                f"Conflicting return reservation for {incident_id}/{run_id} v{parent_version}."
            ) from exc
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def ensure_return_for_decision(
        self,
        package: dict[str, Any],
        decision_log: ReviewDecisionLog,
    ) -> dict[str, Any]:
        """Recover/create a return using the decision already saved in ReviewDecisionLog."""
        incident_id, run_id, parent_version = _extract_package_identity(package)
        saved = decision_log.get_decision(incident_id, run_id, parent_version)
        if saved is None:
            raise ReturnValidationError(
                f"No saved decision found for {incident_id}/{run_id} v{parent_version}."
            )
        return self.create_return_request(package, saved)

    def get_return_handoff(
        self,
        incident_id: str,
        run_id: str,
        parent_version: int,
    ) -> dict[str, Any] | None:
        """Return the read-only handoff data structure for Person 01, or None if absent."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT * FROM review_returns
                WHERE incident_id = ? AND run_id = ? AND parent_version = ?
                """,
                (incident_id, run_id, parent_version),
            ).fetchone()
        if row is None:
            return None
        return {
            "return_id": row["return_id"],
            "incident_id": row["incident_id"],
            "run_id": row["run_id"],
            "parent_version": row["parent_version"],
            "parent_decision_id": row["parent_decision_id"],
            "next_version": row["child_version"],
            "review_question": row["review_question"],
            "requested_by": row["requested_by"],
            "requested_at": row["requested_at"],
            "status": row["status"],
            "read_only": True,
        }

    def link_child_package(
        self,
        child_package: dict[str, Any],
        *,
        parent_version: int,
        linked_at: str | None = None,
    ) -> dict[str, Any]:
        """Link a new read-only child package to its reserved return record.

        Controlled transition only: `awaiting_investigation` -> `linked`.
        Re-linking the exact same child package is idempotent; linking a different
        child package raises ReturnConflictError.
        """
        incident_id, run_id, child_version = _extract_package_identity(child_package)
        if type(parent_version) is not int or parent_version < 1:
            raise ReturnValidationError("parent_version must be a positive integer.")
        if child_version <= parent_version:
            raise ReturnValidationError("child_package version must be greater than parent_version.")

        if child_package.get("applied") is not False:
            raise ReturnValidationError("Unsafe child package: applied must be False.")

        child_ctx = child_package["ctx"]
        report = child_ctx.get("report")
        if isinstance(report, dict) and "read_only_enforced" in report:
            if report["read_only_enforced"] is not True:
                raise ReturnValidationError(
                    "Unsafe child package: report.read_only_enforced must be True when present."
                )

        child_question = _require_non_empty(
            child_ctx.get("review_question"), "child ctx.review_question"
        )
        digest = _package_digest(child_package)
        link_ts = _require_non_empty(linked_at, "linked_at") if linked_at is not None else _utc_now_iso()

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT * FROM review_returns
                WHERE incident_id = ? AND run_id = ? AND parent_version = ?
                """,
                (incident_id, run_id, parent_version),
            ).fetchone()
            if row is None:
                raise ReturnValidationError(
                    f"No return request found for {incident_id}/{run_id} v{parent_version}."
                )
            if child_version != row["child_version"]:
                raise ReturnValidationError(
                    f"Child version v{child_version} does not match reserved version v{row['child_version']}."
                )
            if child_question != row["review_question"]:
                raise ReturnValidationError(
                    "Child ctx.review_question does not match the original reviewer question."
                )

            if row["status"] == "linked":
                if row["linked_child_digest"] == digest:
                    conn.execute("COMMIT")
                    return self._row_to_dict(row)
                raise ReturnConflictError(
                    f"Return for {incident_id}/{run_id} v{parent_version} is already linked "
                    "to a different child package."
                )

            conn.execute(
                """
                UPDATE review_returns
                SET status = 'linked', linked_at = ?, linked_child_digest = ?
                WHERE return_id = ? AND status = 'awaiting_investigation'
                """,
                (link_ts, digest, row["return_id"]),
            )
            updated = conn.execute(
                "SELECT * FROM review_returns WHERE return_id = ?",
                (row["return_id"],),
            ).fetchone()
            conn.execute("COMMIT")
            return self._row_to_dict(updated)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def list_returns(
        self,
        incident_id: str | None = None,
        run_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """List return records in chronological order."""
        clauses: list[str] = []
        params: list[Any] = []
        if incident_id is not None:
            clauses.append("incident_id = ?")
            params.append(incident_id)
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM review_returns {where} ORDER BY parent_version ASC, rowid ASC"
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def get_lineage(
        self,
        incident_id: str,
        run_id: str,
        decision_log: ReviewDecisionLog | None = None,
    ) -> list[dict[str, Any]]:
        """Build version lineage using ReviewDecisionLog as the single source of truth for decisions."""
        returns = self.list_returns(incident_id=incident_id, run_id=run_id)
        decisions_by_ver: dict[int, dict[str, Any]] = {}
        if decision_log is not None:
            for dec in decision_log.list_decisions(incident_id=incident_id, run_id=run_id):
                decisions_by_ver[dec["package_version"]] = dec

        returns_by_parent = {item["parent_version"]: item for item in returns}
        returns_by_child = {item["child_version"]: item for item in returns}

        versions = sorted(
            set(decisions_by_ver.keys())
            | set(returns_by_parent.keys())
            | set(returns_by_child.keys())
        )
        lineage: list[dict[str, Any]] = []
        for ver in versions:
            ret_out = returns_by_parent.get(ver)
            ret_in = returns_by_child.get(ver)
            dec = decisions_by_ver.get(ver)
            lineage.append(
                {
                    "version": ver,
                    "decision": dec,
                    "parent_version": ret_in["parent_version"] if ret_in else None,
                    "triggered_by_question": ret_in["review_question"] if ret_in else None,
                    "return_request": ret_out,
                    "return_status": ret_out["status"] if ret_out else None,
                    "child_version": ret_out["child_version"] if ret_out else None,
                    "awaiting_child": bool(ret_out and ret_out["status"] == "awaiting_investigation"),
                }
            )
        return lineage


def render_return_panel_html(
    package: dict[str, Any],
    lineage: list[dict[str, Any]],
) -> str:
    """Render parent/child return metadata and lineage (all text HTML-escaped)."""
    incident_id, run_id, version = _extract_package_identity(package)
    entry = next((item for item in lineage if item.get("version") == version), None)

    banners: list[str] = []
    if entry and entry.get("parent_version") is not None:
        banners.append(
            '<p class="note">'
            f"<strong>Follow-up package v{_esc(version)}</strong> — "
            f"Parent: <strong>v{_esc(entry['parent_version'])}</strong>. "
            f"Triggering question: {_esc(entry.get('triggered_by_question') or 'Not provided')}"
            "</p>"
        )
    if entry and entry.get("return_request"):
        ret = entry["return_request"]
        if ret.get("status") == "linked":
            status_text = f"Returned for more investigation · Linked to v{ret.get('child_version')}"
        else:
            status_text = (
                f"Review ended · Awaiting new read-only investigation (reserved v{ret.get('child_version')})"
            )
        banners.append(
            '<p class="note">'
            f"<strong>{_esc(status_text)}</strong><br>"
            f"Question: {_esc(ret.get('review_question'))}"
            "</p>"
        )

    if lineage:
        rows = []
        for item in lineage:
            dec = item.get("decision")
            dec_text = (
                f"{dec.get('decision')} by {dec.get('reviewer')} ({dec.get('timestamp')})"
                if isinstance(dec, dict)
                else "No decision yet"
            )
            parent_text = f"v{item['parent_version']}" if item.get("parent_version") is not None else "—"
            child_text = (
                f"v{item['child_version']} ({item.get('return_status')})"
                if item.get("child_version") is not None
                else "—"
            )
            question = (
                item.get("return_request", {}).get("review_question")
                if isinstance(item.get("return_request"), dict)
                else item.get("triggered_by_question")
            )
            rows.append(
                "<tr>"
                f"<td>v{_esc(item.get('version'))}</td>"
                f"<td>{_esc(parent_text)}</td>"
                f"<td>{_esc(child_text)}</td>"
                f"<td>{_esc(dec_text)}</td>"
                f"<td>{_esc(question or '—')}</td>"
                "</tr>"
            )
        table_html = (
            "<table><thead><tr><th>Version</th><th>Parent</th><th>Return</th>"
            "<th>Decision</th><th>Question</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
        )
    else:
        table_html = '<p class="muted">No return lineage recorded yet for this incident run.</p>'

    return (
        '<section class="card wrap" id="return-lineage">'
        "<h2>F. Return Lineage &amp; Parent Links</h2>"
        f'<p class="muted">Incident {_esc(incident_id)} · Run {_esc(run_id)} · Read-only handoff metadata</p>'
        f"{''.join(banners)}"
        f"{table_html}"
        "</section>"
    )


def render_versioned_review_page_html(
    package: dict[str, Any],
    decision_log: ReviewDecisionLog,
    return_log: ReviewReturnLog,
    *,
    action_url: str = "/review/decision",
    error_message: str | None = None,
    include_live_graph_script: bool = False,
) -> str:
    """Render the summary, decision panel, and return lineage for one package version."""
    incident_id, run_id, _ = _extract_package_identity(package)
    base_html = render_review_page_html(
        package,
        decision_log,
        action_url=action_url,
        error_message=error_message,
        include_live_graph_script=include_live_graph_script,
    )
    lineage = return_log.get_lineage(incident_id, run_id, decision_log=decision_log)
    return_panel = render_return_panel_html(package, lineage)
    return base_html.replace("</main>", f"{return_panel}\n</main>", 1)
