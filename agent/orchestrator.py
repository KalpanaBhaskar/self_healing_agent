"""Person 03 Orchestrator preserving shared entry point:

    async run_incident_agent(signal, trace_path) -> dict

Supports injectable replaceable evidence clients (Person 2's MCP gateway or local stand-in),
SQLite checkpoint persistence via LangGraph's AsyncSqliteSaver, JSONL tracing, and CLI demo mode.
"""

from __future__ import annotations

import argparse
import re
import asyncio
import json
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agent.config import AgentConfig
from agent.evidence_client import EvidenceClientProtocol, GuardedEvidenceClient, LocalEvidenceClient
from agent.graph import GraphDependencies, build_investigation_graph
from agent.llm import ModelProvider, build_model_provider
from agent.memory import SQLiteMemoryStore
from agent.playbooks import PlaybookRegistry
from agent.tracing import TraceLogger


async def run_incident_agent(
    signal: dict[str, Any],
    trace_path: str | Path,
    *,
    evidence_client: EvidenceClientProtocol | Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    config: AgentConfig | None = None,
    model: ModelProvider | None = None,
    bundle_dir: str | Path | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """Shared Person 3 entry point compatible with Team_Work_Split.pdf p.3 & p.6.

    Parameters
    ----------
    signal:
        Alert / incident signal dictionary (supports `alert_id` or `incident_id`).
    trace_path:
        Output path for the JSONL investigation trace (one JSON event per line).
    evidence_client:
        Optional replaceable async evidence backend exposing `call_tool(name, args)`
        (or an async callable `(name, args) -> dict`). Falls back to `LocalEvidenceClient`.
    config:
        Optional `AgentConfig` override for budgets, DB paths, reports dir, or model settings.
    model:
        Optional `ModelProvider` override. Defaults to `SimulatedModel` when no API key is configured.
    bundle_dir:
        Optional local run-folder path for `LocalEvidenceClient`.
    thread_id:
        Optional LangGraph checkpoint thread ID (defaults to `incident_id`).

    Returns
    -------
    dict
        Validated Level 1 RCA approval package dictionary compatible with Person 4's dashboard.
    """
    cfg = config or AgentConfig()
    incident_id = str(signal.get("incident_id") or signal.get("alert_id") or f"INC-{signal.get('run_id', 'UNKNOWN')}")
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}", incident_id):
        raise ValueError("Invalid incident identifier")
    trace_file = Path(trace_path)

    trace = TraceLogger(
        trace_path=trace_file,
        incident_id=incident_id,
        model_provider=cfg.model.provider,
        model_name=cfg.model.model_name,
        prompt_version=cfg.model.prompt_version,
        seed=cfg.model.seed,
        temperature=cfg.model.temperature,
    )

    backend = evidence_client if evidence_client is not None else LocalEvidenceClient(bundle_dir=bundle_dir)
    guarded_client = GuardedEvidenceClient(
        backend=backend,
        trace_logger=trace,
        allowed_tools=cfg.allowed_tools,
        max_tool_calls=cfg.budget.max_tool_calls,
    )
    guarded_client.platform_tools = getattr(backend, "platform_tools", False)
    guarded_client.environment = getattr(backend, "source", "live")
    active_model = model if model is not None else build_model_provider(cfg.model)
    registry = PlaybookRegistry(cfg.playbooks_dir)
    memory = SQLiteMemoryStore(cfg.memory_db_path) if cfg.enable_sqlite_memory else None

    deps = GraphDependencies(
        config=cfg,
        evidence_client=guarded_client,
        model=active_model,
        playbooks=registry,
        trace=trace,
        memory=memory,
    )
    workflow = build_investigation_graph(deps)

    initial_state: dict[str, Any] = {
        "raw_signal": dict(signal),
        "trace_path": str(trace_file),
        "round_number": 1,
        "re_evaluation_count": 0,
        "start_time_monotonic": time.monotonic(),
        "evidence": [],
        "missing_evidence": [],
        "executed_tool_calls": [],
        "attempted_tool_keys": [],
        "hypotheses": [],
        "security_flags": [],
    }

    effective_thread_id = thread_id or incident_id
    run_config = {"configurable": {"thread_id": effective_thread_id}}

    if cfg.enable_sqlite_checkpoint:
        cfg.checkpoint_db_path.parent.mkdir(parents=True, exist_ok=True)
        async with AsyncSqliteSaver.from_conn_string(str(cfg.checkpoint_db_path)) as checkpointer:
            compiled = workflow.compile(checkpointer=checkpointer)
            final_state = await compiled.ainvoke(initial_state, config=run_config)
    else:
        compiled = workflow.compile()
        final_state = await compiled.ainvoke(initial_state)

    return final_state["final_package"]


def _cli() -> None:
    parser = argparse.ArgumentParser(description="Run Person 03 Level 1 RCA Investigation Agent")
    parser.add_argument("--signal", required=True, help="Path to alert/signal JSON file")
    parser.add_argument("--bundle-dir", required=False, help="Path to local evidence bundle folder")
    parser.add_argument("--trace", default="reports/trace.jsonl", help="Output path for JSONL trace")
    parser.add_argument("--reports-dir", default="reports", help="Directory to save JSON RCA report")
    parser.add_argument("--checkpoint-db", default="agent/memory/langgraph_checkpoints.sqlite3", help="SQLite checkpoint DB path")
    parser.add_argument("--memory-db", default="agent/memory/agent_memory.sqlite3", help="SQLite memory DB path")
    args = parser.parse_args()

    signal_data = json.loads(Path(args.signal).read_text(encoding="utf-8"))
    cfg = AgentConfig(
        reports_dir=Path(args.reports_dir),
        checkpoint_db_path=Path(args.checkpoint_db),
        memory_db_path=Path(args.memory_db),
    )
    package = asyncio.run(
        run_incident_agent(
            signal=signal_data,
            trace_path=args.trace,
            config=cfg,
            bundle_dir=args.bundle_dir,
        )
    )
    print(json.dumps(package, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    _cli()
