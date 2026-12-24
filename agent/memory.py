"""SQLite agent memory store (incidents, hypotheses, evidence index, reports, FTS5 search)
and LangGraph SQLite checkpointer integration.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from agent.state import utc_now_iso


class SQLiteMemoryStore:
    """Agent-owned SQLite store per Open_Meteo_Level1_Clear_Build_Guide.pdf p.6."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._fts_enabled = False
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS incidents (
                    incident_id TEXT PRIMARY KEY,
                    run_id TEXT,
                    alert_id TEXT,
                    signal TEXT,
                    failure_class TEXT,
                    domain TEXT,
                    severity TEXT,
                    status TEXT,
                    first_affected_component TEXT,
                    root_cause TEXT,
                    confidence REAL,
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS hypotheses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    incident_id TEXT NOT NULL,
                    hypothesis_id TEXT NOT NULL,
                    cause_id TEXT,
                    failure_class TEXT,
                    statement TEXT,
                    status TEXT,
                    score REAL,
                    supporting_evidence_ids TEXT,
                    contradicting_evidence_ids TEXT,
                    reasoning TEXT,
                    FOREIGN KEY (incident_id) REFERENCES incidents(incident_id)
                );

                CREATE TABLE IF NOT EXISTS evidence_index (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    incident_id TEXT NOT NULL,
                    evidence_id TEXT NOT NULL,
                    source TEXT,
                    run_id TEXT,
                    observed_at TEXT,
                    locator TEXT,
                    payload_json TEXT,
                    FOREIGN KEY (incident_id) REFERENCES incidents(incident_id)
                );

                CREATE TABLE IF NOT EXISTS reports (
                    incident_id TEXT PRIMARY KEY,
                    report_json TEXT NOT NULL,
                    trace_ref TEXT,
                    usage_json TEXT,
                    saved_at TEXT NOT NULL,
                    FOREIGN KEY (incident_id) REFERENCES incidents(incident_id)
                );
                """
            )
            # Enable SQLite FTS5 for historical incident search (BM25 ranking).
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS incidents_fts
                    USING fts5(incident_id, failure_class, signal, root_cause, first_affected_component);
                    """
                )
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False

    def save_incident_package(self, package: dict[str, Any]) -> None:
        """Persist incident summary, hypotheses, evidence index, and final report."""
        incident_id = package["incident_id"]
        now = utc_now_iso()
        signal_data = package.get("signal", {})
        rca = package.get("rca", {})

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO incidents (
                    incident_id, run_id, alert_id, signal, failure_class, domain,
                    severity, status, first_affected_component, root_cause, confidence, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    incident_id,
                    package.get("run_id"),
                    package.get("alert_id"),
                    signal_data.get("signal", ""),
                    package.get("failure_class", ""),
                    package.get("domain", ""),
                    package.get("severity", ""),
                    package.get("status", ""),
                    package.get("first_affected_component", ""),
                    package.get("root_cause", ""),
                    float(package.get("confidence", 0.0)),
                    now,
                ),
            )

            # Refresh child rows cleanly for idempotent re-runs of the same incident_id.
            conn.execute("DELETE FROM hypotheses WHERE incident_id = ?", (incident_id,))
            for h in list(rca.get("supporting_hypotheses", [])) + list(rca.get("rejected_hypotheses", [])):
                conn.execute(
                    """
                    INSERT INTO hypotheses (
                        incident_id, hypothesis_id, cause_id, failure_class, statement,
                        status, score, supporting_evidence_ids, contradicting_evidence_ids, reasoning
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        incident_id,
                        h.get("hypothesis_id", ""),
                        h.get("cause_id", ""),
                        h.get("failure_class", ""),
                        h.get("statement", ""),
                        h.get("status", "open"),
                        float(h.get("score", 0.0)),
                        json.dumps(h.get("supporting_evidence_ids", [])),
                        json.dumps(h.get("contradicting_evidence_ids", [])),
                        h.get("reasoning", ""),
                    ),
                )

            conn.execute("DELETE FROM evidence_index WHERE incident_id = ?", (incident_id,))
            for ev in package.get("evidence", []):
                conn.execute(
                    """
                    INSERT INTO evidence_index (
                        incident_id, evidence_id, source, run_id, observed_at, locator, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        incident_id,
                        ev.get("evidence_id", ""),
                        ev.get("source", ""),
                        ev.get("run_id", ""),
                        ev.get("observed_at", ""),
                        ev.get("locator", ""),
                        json.dumps(ev.get("payload", {}), ensure_ascii=False),
                    ),
                )

            conn.execute(
                """
                INSERT OR REPLACE INTO reports (incident_id, report_json, trace_ref, usage_json, saved_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    incident_id,
                    json.dumps(package, ensure_ascii=False),
                    package.get("trace_ref", ""),
                    json.dumps(package.get("usage", {}), ensure_ascii=False),
                    now,
                ),
            )

            if self._fts_enabled:
                conn.execute("DELETE FROM incidents_fts WHERE incident_id = ?", (incident_id,))
                conn.execute(
                    """
                    INSERT INTO incidents_fts (incident_id, failure_class, signal, root_cause, first_affected_component)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        incident_id,
                        package.get("failure_class", ""),
                        signal_data.get("signal", ""),
                        package.get("root_cause", ""),
                        package.get("first_affected_component", ""),
                    ),
                )

    def get_report(self, incident_id: str) -> dict[str, Any] | None:
        """Retrieve a previously saved RCA report by incident_id."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT report_json FROM reports WHERE incident_id = ?", (incident_id,)
            ).fetchone()
            if not row:
                return None
            return json.loads(row["report_json"])

    def search_similar_incidents(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Search prior incidents via SQLite FTS5/BM25 (or fallback LIKE query)."""
        clean_query = " ".join(
            token for token in "".join(ch if ch.isalnum() or ch == "_" else " " for ch in query).split()
            if len(token) >= 2
        )
        if not clean_query:
            return []

        with self._connect() as conn:
            if self._fts_enabled:
                fts_expr = " OR ".join(f'"{t}"' for t in clean_query.split()[:8])
                try:
                    rows = conn.execute(
                        """
                        SELECT i.incident_id, i.failure_class, i.domain, i.severity,
                               i.status, i.first_affected_component, i.root_cause, i.confidence,
                               bm25(incidents_fts) AS rank
                        FROM incidents_fts
                        JOIN incidents i ON i.incident_id = incidents_fts.incident_id
                        WHERE incidents_fts MATCH ?
                        ORDER BY rank
                        LIMIT ?
                        """,
                        (fts_expr, limit),
                    ).fetchall()
                    return [dict(r) for r in rows]
                except sqlite3.OperationalError:
                    pass

            like = f"%{clean_query.split()[0]}%"
            rows = conn.execute(
                """
                SELECT incident_id, failure_class, domain, severity, status,
                       first_affected_component, root_cause, confidence
                FROM incidents
                WHERE failure_class LIKE ? OR signal LIKE ? OR root_cause LIKE ?
                LIMIT ?
                """,
                (like, like, like, limit),
            ).fetchall()
            return [dict(r) for r in rows]
