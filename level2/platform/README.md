# Independent integration checks

Run from the repository root on Python 3.10 or newer. The example check needs no Docker, credentials or network.

~~~powershell
python -B -m level2.platform
python -B -m unittest discover -s tests -p test_handoff.py
~~~

Expected outcomes are PASS for confirmed and uncertain with pending_review, and PASS for false_alarm with not_required_false_alarm. All have applied=false. These are synthetic order-processing examples, not weather-specific rules. No live teammate code or Groq calls are used by the offline examples.

## Who uses which JSON

Each file under examples/ contains the entire proposed package. Use the indicated portions for development. Keep example answers out of prompts and out of the reviewer.

| Owner | Entry point | Inputs | Return |
| --- | --- | --- | --- |
| Person 1 | level2.platform.context(report) | Current saved incident report | ctx with incident_id, run_id, integer version, signal, original report and optional review_question |
| Person 2 | level2.evidence.analyze(ctx) | Only ctx | impact with timeline, upstream, downstream, affected, missing and evidence_ids lists |
| Person 3 | level2.advice.advise(ctx, impact) | ctx and impact | advice with action, target, proposal, rationale, risks, impact, validation, rollback, evidence_ids and applied=false |
| Person 4 | level2.review.package(ctx, impact, advice) | All three prior objects | ctx, impact, advice, version, approval_status and applied=false |

Use synchronous Python functions at the boundary. Use an adapter for async implementations. An affected component has component, status (observed or possible) and evidence_ids. Evidence IDs must refer to ctx.report.evidence. Include newly collected evidence in the report before validating references. Pass null for an unknown target and for an absent proposal. A change proposal needs a target and supporting evidence. The validator checks structure and references, not the factual correctness of claims.

## Test a real incident

Select a completed report on the local dashboard and click **Download team JSON**. This downloads ctx only. It retains the original evidence, log excerpts, source snippets and group details where available. Treat it as private project data. Use the synthetic examples when distributing test data.

~~~powershell
python -B -m level2.platform "$HOME/Downloads/incident-context.json"
~~~

Use your actual download path if different. The checker also accepts an original report or an entire sample package. A later review can supply context(report, version=2, review_question="Which field is documented?"). Keep prior versions unchanged.

## Final merge

Once the three teammates export their functions, call assemble(ctx, analyze, advise, package) from level2.platform. The adapter validates each return before calling the next stage. It passes copies to protect the original input. It does not sandbox external modules. Keep credentials and write permissions out of the investigation process. A human decision belongs in a separate log. No approval should trigger execution. The live review currently stops after diagnosis and exports ctx. Wiring real teammates' modules is Task 7.
