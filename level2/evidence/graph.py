"""Dependency graph construction and cycle-safe traversal for Person 2.

Edges are recorded dependencies only: explicit edge lists carried by the
report or evidence payloads, plus the generic platform pipeline topology
(agent/config.py DEFAULT_PIPELINE_TOPOLOGY). Edge direction is producer ->
consumer, i.e. upstream -> downstream.
"""

from __future__ import annotations

from typing import Any, Iterable

from .normalize import canonical_component, slug

# Mirrors DEFAULT_PIPELINE_TOPOLOGY in agent/config.py. Kept local so this
# module stays importable without the agent package.
DEFAULT_EDGES: tuple[tuple[str, str], ...] = (
    ("upstream_api", "fetch"),
    ("fetch", "raw_store"),
    ("raw_store", "validate"),
    ("validate", "transform"),
    ("transform", "load"),
    ("load", "aggregates"),
    ("aggregates", "dashboard_consumers"),
)

_EDGE_KEYS = (("source", "target"), ("src", "dst"), ("from", "to"),
              ("upstream", "downstream"), ("producer", "consumer"),
              ("parent", "child"))
_DEP_LIST_KEYS = ("dependencies", "depends_on", "requires", "needs")


def _edge(src: Any, dst: Any) -> tuple[str, str] | None:
    a, b = canonical_component(src), canonical_component(dst)
    if a and b and a != b:
        return (a, b)
    return None


def _pairs_from_list(items: Any) -> Iterable[tuple[str, str]]:
    """Yield (producer, consumer) edges from lists of pairs/dicts."""
    if not isinstance(items, list):
        return
    for item in items:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            edge = _edge(item[0], item[1])
            if edge:
                yield edge
        elif isinstance(item, dict):
            for skey, dkey in _EDGE_KEYS:
                if item.get(skey) is not None and item.get(dkey) is not None:
                    edge = _edge(item[skey], item[dkey])
                    if edge:
                        yield edge
                    break


def _pairs_from_map(mapping: Any, invert: bool = False) -> Iterable[tuple[str, str]]:
    """Yield edges from {component: [deps]} style maps.

    Default reading: keys depend on values, so value -> key. With invert=True
    the map is read as {producer: [consumers]}.
    """
    if not isinstance(mapping, dict):
        return
    for key, values in mapping.items():
        deps = values if isinstance(values, list) else [values]
        for dep in deps:
            edge = _edge(dep, key) if not invert else _edge(key, dep)
            if edge:
                yield edge


def _pairs_from_obj(obj: Any) -> Iterable[tuple[str, str]]:
    """Extract dependency edges from a dict that may carry several formats."""
    if not isinstance(obj, dict):
        return
    for key in _DEP_LIST_KEYS:
        value = obj.get(key)
        if isinstance(value, list):
            yield from _pairs_from_list(value)
        elif isinstance(value, dict):
            yield from _pairs_from_map(value)
    # {"upstream": [...], "downstream": [...]} scoped to a named component.
    owner = obj.get("component") or obj.get("task") or obj.get("name")
    if owner:
        owner_name = canonical_component(owner)
        for key, direction in (("upstream", False), ("depends_on", False),
                               ("requires", False), ("downstream", True)):
            values = obj.get(key)
            if not isinstance(values, list):
                continue
            for other in values:
                edge = _edge(other, owner_name) if not direction else _edge(owner_name, other)
                if edge:
                    yield edge


def edges_from_report(report: dict[str, Any]) -> set[tuple[str, str]]:
    """Collect recorded dependency edges declared on the report itself."""
    edges: set[tuple[str, str]] = set()
    for key in ("dependencies", "dependency_graph", "graph", "topology"):
        value = report.get(key)
        if isinstance(value, list):
            edges.update(_pairs_from_list(value))
        elif isinstance(value, dict):
            # A dict may be {node: [deps]} or a container of edge lists.
            if any(isinstance(v, list) and v and isinstance(v[0], (list, tuple, dict))
                   for v in value.values()):
                for sub in value.values():
                    edges.update(_pairs_from_list(sub))
            else:
                edges.update(_pairs_from_map(value))
                edges.update(_pairs_from_obj(value))
    return edges


def edges_from_evidence(records: list[dict[str, Any]]) -> set[tuple[str, str]]:
    """Collect dependency edges declared inside evidence payloads."""
    edges: set[tuple[str, str]] = set()
    for record in records:
        payload = record.get("payload")
        edges.update(_pairs_from_obj(payload))
        # Payloads may nest the declaration one level down (e.g. body.config).
        if isinstance(payload, dict):
            for value in payload.values():
                if isinstance(value, dict):
                    edges.update(_pairs_from_obj(value))
    return edges


def adjacency(edges: Iterable[tuple[str, str]]) -> dict[str, set[str]]:
    adj: dict[str, set[str]] = {}
    for src, dst in edges:
        adj.setdefault(src, set()).add(dst)
    return adj


def _reach(adj: dict[str, set[str]], start: str, reverse: bool = False) -> set[str]:
    """BFS reachable set. Cycle-safe: each node is visited at most once."""
    if not start:
        return set()
    # Build reverse adjacency lazily for upstream queries.
    if reverse:
        radj: dict[str, set[str]] = {}
        for src, dsts in adj.items():
            for dst in dsts:
                radj.setdefault(dst, set()).add(src)
        adj = radj
    seen = {start}
    queue = [start]
    while queue:
        node = queue.pop()
        for nxt in adj.get(node, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    seen.discard(start)
    return seen


def ancestors(adj: dict[str, set[str]], node: str) -> set[str]:
    """Upstream producers reachable from `node`."""
    return _reach(adj, node, reverse=True)


def descendants(adj: dict[str, set[str]], node: str) -> set[str]:
    """Downstream consumers reachable from `node`."""
    return _reach(adj, node)
