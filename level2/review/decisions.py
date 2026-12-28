"""Person 04 Level 2 persistent, append-only human review decision log.

Stores human review decisions (approve, reject, request_more_investigation) in
a separate SQLite database. Never modifies approval packages, investigation
reports, or investigated systems, and never executes remediation.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import html
from pathlib import Path
import sqlite3
from typing import Any
from uuid import uuid4

from level2.review.summary import render_summary_html

VALID_DECISIONS = ("approve", "reject", "request_more_investigation")

_DECISION_DISPLAY_LABELS = {
    "approve": "Approved · Not applied",
    "reject": "Rejected · Not applied",
    "request_more_investigation": "More investigation requested · Not applied",
}

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS review_decisions (
    decision_id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    package_version INTEGER NOT NULL CHECK (package_version >= 1),
    reviewer TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approve', 'reject', 'request_more_investigation')),
    reason TEXT NOT NULL,
    review_question TEXT,
    UNIQUE (incident_id, run_id, package_version)
);
"""


class DecisionValidationError(ValueError):
    """Raised when a submitted review decision fails contract validation."""


class DuplicateDecisionError(DecisionValidationError):
    """Raised when a decision already exists for the same incident, run, and version."""


class StaleVersionError(DecisionValidationError):
    """Raised when a decision targets an outdated or mismatched package version."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _require_non_empty(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DecisionValidationError(f"{field_name} is required and must be a non-empty string.")
    return value.strip()


def _is_false_alarm(package: dict[str, Any]) -> bool:
    return package.get("approval_status") == "not_required_false_alarm"


def _extract_identity(package: dict[str, Any]) -> tuple[str, str, int]:
    if not isinstance(package, dict):
        raise DecisionValidationError("Package must be a JSON object.")
    ctx = package.get("ctx")
    if not isinstance(ctx, dict):
        raise DecisionValidationError("Package is missing a valid 'ctx' object.")
    incident_id = _require_non_empty(ctx.get("incident_id"), "ctx.incident_id")
    run_id = _require_non_empty(ctx.get("run_id"), "ctx.run_id")
    version = package.get("version")
    if type(version) is not int or version < 1:
        raise DecisionValidationError("package.version must be a positive integer.")
    if type(ctx.get("version")) is not int or ctx["version"] != version:
        raise DecisionValidationError("package.version must match ctx.version.")
    return incident_id, run_id, version


class ReviewDecisionLog:
    """Append-only SQLite store for human review decisions."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute(_CREATE_TABLE_SQL)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "decision_id": row["decision_id"],
            "incident_id": row["incident_id"],
            "run_id": row["run_id"],
            "package_version": row["package_version"],
            "reviewer": row["reviewer"],
            "timestamp": row["timestamp"],
            "decision": row["decision"],
            "reason": row["reason"],
            "review_question": row["review_question"],
        }

    def record_decision(
        self,
        package: dict[str, Any],
        *,
        decision: str,
        reviewer: str,
        reason: str,
        review_question: str | None = None,
        current_version: int | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        """Validate and append a single human review decision.

        Never mutates the approval package and never executes remediation.
        """
        incident_id, run_id, package_version = _extract_identity(package)

        if _is_false_alarm(package):
            raise DecisionValidationError(
                "No approval required — False alarm. Decisions are not allowed for this package."
            )

        if not isinstance(decision, str) or decision not in VALID_DECISIONS:
            raise DecisionValidationError(
                f"Invalid decision {decision!r}; expected one of {', '.join(VALID_DECISIONS)}."
            )

        clean_reviewer = _require_non_empty(reviewer, "reviewer")
        clean_reason = _require_non_empty(reason, "reason")

        if decision == "request_more_investigation":
            clean_question: str | None = _require_non_empty(review_question, "review_question")
        else:
            if review_question is not None and (
                not isinstance(review_question, str) or not review_question.strip()
            ):
                clean_question = None
            elif isinstance(review_question, str):
                clean_question = review_question.strip()
            else:
                clean_question = None

        if current_version is not None:
            if type(current_version) is not int or current_version < 1:
                raise DecisionValidationError("current_version must be a positive integer.")
            if package_version != current_version:
                raise StaleVersionError(
                    f"Stale package version {package_version}; current version is {current_version}."
                )

        record_ts = (
            _require_non_empty(timestamp, "timestamp") if timestamp is not None else _utc_now_iso()
        )
        decision_id = str(uuid4())

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            max_row = conn.execute(
                """
                SELECT MAX(package_version) AS max_ver
                FROM review_decisions
                WHERE incident_id = ? AND run_id = ?
                """,
                (incident_id, run_id),
            ).fetchone()
            max_ver = max_row["max_ver"] if max_row is not None else None
            if max_ver is not None and package_version < max_ver:
                raise StaleVersionError(
                    f"Package version {package_version} is outdated; latest decided version is {max_ver}."
                )

            existing = conn.execute(
                """
                SELECT decision, reviewer
                FROM review_decisions
                WHERE incident_id = ? AND run_id = ? AND package_version = ?
                """,
                (incident_id, run_id, package_version),
            ).fetchone()
            if existing is not None:
                if existing["decision"] != decision or existing["reviewer"] != clean_reviewer:
                    raise DuplicateDecisionError(
                        f"Conflicting decision already recorded for {incident_id}/{run_id} "
                        f"v{package_version} by {existing['reviewer']} ({existing['decision']})."
                    )
                raise DuplicateDecisionError(
                    f"Duplicate decision already recorded for {incident_id}/{run_id} "
                    f"v{package_version}."
                )

            try:
                conn.execute(
                    """
                    INSERT INTO review_decisions (
                        decision_id, incident_id, run_id, package_version,
                        reviewer, timestamp, decision, reason, review_question
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        decision_id,
                        incident_id,
                        run_id,
                        package_version,
                        clean_reviewer,
                        record_ts,
                        decision,
                        clean_reason,
                        clean_question,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateDecisionError(
                    f"A decision already exists for {incident_id}/{run_id} v{package_version}."
                ) from exc

            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

        return {
            "decision_id": decision_id,
            "incident_id": incident_id,
            "run_id": run_id,
            "package_version": package_version,
            "reviewer": clean_reviewer,
            "timestamp": record_ts,
            "decision": decision,
            "reason": clean_reason,
            "review_question": clean_question,
        }

    def get_decision(
        self,
        incident_id: str,
        run_id: str,
        package_version: int,
    ) -> dict[str, Any] | None:
        """Return the recorded decision for a specific package version, or None."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT * FROM review_decisions
                WHERE incident_id = ? AND run_id = ? AND package_version = ?
                """,
                (incident_id, run_id, package_version),
            ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def list_decisions(
        self,
        incident_id: str | None = None,
        run_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """List recorded decisions in chronological append order."""
        clauses: list[str] = []
        params: list[Any] = []
        if incident_id is not None:
            clauses.append("incident_id = ?")
            params.append(incident_id)
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM review_decisions {where} ORDER BY rowid ASC"
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_dict(row) for row in rows]


def render_decision_panel_html(
    package: dict[str, Any],
    *,
    current_decision: dict[str, Any] | None = None,
    history: list[dict[str, Any]] | None = None,
    action_url: str = "/review/decision",
    error_message: str | None = None,
) -> str:
    """Render the HTML human-review decision panel and history (all input escaped)."""
    incident_id, run_id, version = _extract_identity(package)
    history_items = history or []

    error_html = (
        f'<p class="warn" role="alert">{_esc(error_message)}</p>'
        if error_message
        else ""
    )

    if current_decision is not None:
        label = _DECISION_DISPLAY_LABELS.get(
            str(current_decision.get("decision")),
            str(current_decision.get("decision")),
        )
        question_html = (
            f"<p><strong>Investigation question:</strong> {_esc(current_decision['review_question'])}</p>"
            if current_decision.get("review_question")
            else ""
        )
        panel_body = (
            '<div class="finding" data-decision-recorded="true">'
            f'<p><span class="tag not-applied">{_esc(label)}</span></p>'
            f"<p><strong>Reviewer:</strong> {_esc(current_decision.get('reviewer'))}</p>"
            f"<p><strong>Recorded at:</strong> {_esc(current_decision.get('timestamp'))}</p>"
            f"<p><strong>Reason:</strong> {_esc(current_decision.get('reason'))}</p>"
            f"{question_html}"
            '<p class="muted">This package version has already been decided and cannot be decided again. '
            "No remediation or retry was executed.</p>"
            "</div>"
        )
    elif _is_false_alarm(package):
        panel_body = (
            '<div class="finding" data-no-approval-required="true">'
            '<p><span class="tag not-applied">No approval required — False alarm</span></p>'
            '<p class="muted">No human approval, rejection, or follow-up request is required for this package.</p>'
            "</div>"
        )
    else:
        panel_body = f"""<form method="post" action="{_esc(action_url)}" data-decision-form="true">
  <input type="hidden" name="incident_id" value="{_esc(incident_id)}">
  <input type="hidden" name="run_id" value="{_esc(run_id)}">
  <input type="hidden" name="package_version" value="{_esc(version)}">
  <p><label><strong>Reviewer identity</strong><br>
    <input type="text" name="reviewer" required style="width:100%;max-width:420px;padding:6px">
  </label></p>
  <p><label><strong>Reason</strong><br>
    <textarea name="reason" required rows="3" style="width:100%;padding:6px"></textarea>
  </label></p>
  <p><label><strong>Investigation question</strong> <span class="muted">(required for Request more investigation)</span><br>
    <textarea name="review_question" rows="2" style="width:100%;padding:6px"></textarea>
  </label></p>
  <p style="display:flex;gap:10px;flex-wrap:wrap">
    <button type="submit" name="decision" value="approve" class="tag">Approve</button>
    <button type="submit" name="decision" value="reject" class="tag gold">Reject</button>
    <button type="submit" name="decision" value="request_more_investigation" class="tag not-applied">Request more investigation</button>
  </p>
  <p class="muted">Recording a decision only appends to the separate review log. Nothing is executed or applied.</p>
</form>"""

    if history_items:
        rows = "".join(
            "<tr>"
            f"<td>v{_esc(item.get('package_version'))}</td>"
            f"<td>{_esc(_DECISION_DISPLAY_LABELS.get(str(item.get('decision')), str(item.get('decision'))))}</td>"
            f"<td>{_esc(item.get('reviewer'))}</td>"
            f"<td>{_esc(item.get('timestamp'))}</td>"
            f"<td>{_esc(item.get('reason'))}</td>"
            f"<td>{_esc(item.get('review_question') or '—')}</td>"
            "</tr>"
            for item in history_items
        )
        history_html = (
            "<table><thead><tr><th>Version</th><th>Decision</th><th>Reviewer</th>"
            "<th>Timestamp</th><th>Reason</th><th>Question</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
        )
    else:
        history_html = '<p class="muted">No decisions recorded yet for this incident run.</p>'

    return (
        '<section class="card wrap" id="human-review-decisions">'
        "<h2>E. Human Review Decision</h2>"
        f"{error_html}"
        f"{panel_body}"
        "<h3>Decision History</h3>"
        f"{history_html}"
        "</section>"
    )


def render_review_page_html(
    package: dict[str, Any],
    decision_log: ReviewDecisionLog,
    *,
    action_url: str = "/review/decision",
    error_message: str | None = None,
    include_live_graph_script: bool = False,
) -> str:
    """Render the full summary UI together with the separate review decision panel."""
    incident_id, run_id, version = _extract_identity(package)
    base_html = render_summary_html(
        package,
        include_live_graph_script=include_live_graph_script,
    )
    current = decision_log.get_decision(incident_id, run_id, version)
    history = decision_log.list_decisions(incident_id=incident_id, run_id=run_id)
    panel = render_decision_panel_html(
        package,
        current_decision=current,
        history=history,
        action_url=action_url,
        error_message=error_message,
    )
    return base_html.replace("</main>", f"{panel}\n</main>", 1)
