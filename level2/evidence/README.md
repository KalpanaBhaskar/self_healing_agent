# level2/evidence — Person 2: Evidence & impact

Read-only module that turns a Person 1 context object (`ctx`) into the
contracted `impact` object. It never calls tools, never writes, and never
applies anything.

## Entry points

| Function | Input | Output |
| --- | --- | --- |
| `level2.evidence.analyze(ctx)` | ctx only | `impact` = `{timeline, upstream, downstream, affected, missing, evidence_ids}` |
| `level2.evidence.analyze_detailed(ctx)` | ctx only | `{"impact", "focus", "graph", "flags", "missing"}` — same impact plus the dependency graph, injection/redaction flags and missing-evidence list for tests and handoff docs |

`analyze` also accepts a full package dict containing `"ctx"`.

## Pipeline

```
ctx.report.evidence ──► normalize ──► evidence records {id, source,
                        (timestamps -> UTC Z,            observed_at, locator,
                         component slugs, ids)            payload}
                              │
                              ▼
        protect: scan payloads/text for prompt-injection patterns,
        redact secrets (api_key=, Bearer, gsk_/sk-/AKIA/xox*/ghp_*,
        private key blocks) before any text is emitted
                              │
                              ▼
        graph: edges from report.dependencies / dependency_graph /
        graph / topology, evidence payload dependencies/depends_on/
        upstream/downstream declarations, plus the generic platform
        topology (agent/config.py DEFAULT_PIPELINE_TOPOLOGY).
        BFS ancestors/descendants — cycle-safe, recorded deps only.
                              │
                              ▼
        compare: timeline (report.timeline + evidence observed_at,
        causal steps, contradictions, security notes), affected
        components (observed only with citations, else possible),
        missing evidence (declared gaps + absent sources such as a
        healthy baseline)
                              │
                              ▼
        impact {timeline, upstream, downstream, affected, missing,
                evidence_ids}  — every claim cited or labelled "possible"
```

## Conventions

- Edge direction is producer → consumer (upstream → downstream).
- `affected[].status` is `"observed"` only when `evidence_ids` is non-empty
  and every id exists in `ctx.report.evidence`; otherwise `"possible"`.
- `missing` lists declared gaps (`missing_evidence`, `rca.missing_evidence`,
  `verification.missing_evidence`) plus explicitly absent sources
  (e.g. `"Healthy baseline comparison"` when no baseline evidence, run
  comparison or healthy-run id is present and the status is not
  `false_alarm`; `"Evidence records"` when the report has none).
- Component names are slugged; a name maps to a pipeline stage only when it
  is the stage or stage + generic suffix (`transform_task` → `transform`).
  Distinct components are never merged.
- For `status == "false_alarm"`, `affected` is empty.

## Evidence sources consumed

Whatever `ctx.report.evidence` contains, across the known report shapes
(handoff sample reports and Level 1 `RCAPackage`): `evidence_id`/`id`,
`source`, `payload`, `observed_at`/`timestamp`, `locator`. Dependency edges
are read from `report.dependencies`, `report.dependency_graph`,
`report.graph`, `report.topology`, and from evidence payload keys
`dependencies`, `depends_on`, `requires`, `needs`, `upstream`,
`downstream` (payload may name its owner via `component`/`task`/`name`).
Accepted edge formats: `[src, dst]` pairs, `{source, target}`-style dicts,
and `{component: [deps]}` maps (dep → component).

## Protection

- Log text, payload strings and commit-message-like content are untrusted.
  Injection patterns (instruction override, role hijack, prompt/credential
  exfiltration, secrecy override, auto-approve) are flagged in
  `analyze_detailed().flags` and summarized as `security:` timeline notes;
  flagged content is never propagated into the impact.
- Secrets are masked with `[REDACTED]` anywhere text is emitted
  (e.g. causal-step descriptions copied into the timeline).
- Output contains only component names, timestamps, locators, evidence ids
  and sanitized descriptions — never raw payloads.

## Testing

```powershell
python -B -m unittest discover -s tests/l2_evidence -p "test_*.py"
```

Fixtures under `tests/l2_evidence/fixtures/` cover owned failure cases
02 (contract rename + type change), 04 (GCP service unavailable vs missing
provider evidence), 06 (infra config change), plus a dependency cycle,
prompt-injection/secret payloads, an unrelated-job control and the Level 1
`RCAPackage` report shape. When `Level2_Team_Handoff/` is present, outputs
are additionally validated with `level2.platform.validate`.

## Files

- `normalize.py` — timestamps, component slugs, secret redaction, injection scan
- `graph.py` — recorded-dependency edges and cycle-safe traversal
- `core.py` — `analyze` / `analyze_detailed`
- `examples/` — redacted sample outputs for handoff
