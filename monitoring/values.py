"""Check numeric observations, using only earlier distinct readings per partition."""
from datetime import datetime, timedelta
from math import isfinite
from statistics import median


def assess_values(runs, rules):
    history = {}
    for row in sorted(runs, key=lambda r: r.get("received_at") or r["started_at"]):
        fields = row.pop("reading", None)
        if row["status"] != "success" or not isinstance(fields, dict):
            continue
        findings = []
        for field, rule in rules.items():
            value = fields.get(field)
            if type(value) not in (float, int) or not isfinite(value):
                continue
            evidence = dict(field=field, value=value, label=rule["label"], unit=rule["unit"])
            if not rule["min"] <= value <= rule["max"]:
                findings.append(dict(evidence, rule="range", lower=rule["min"], upper=rule["max"]))
                continue
            if "max_shift" not in rule or not row.get("observed_at") or row.get("stale"):
                continue
            stamp = datetime.fromisoformat(row["observed_at"])
            series = history.setdefault((row["partition_key"], field), {})
            prior = sorted((t for t in series if stamp-timedelta(hours=6) <= t < stamp))[-12:]
            if len(prior) >= 5:
                baseline = median(series[t][0] for t in prior)
                if abs(value-baseline) > rule["max_shift"]:
                    findings.append(dict(evidence, rule="shift", median=baseline,
                                         limit=rule["max_shift"], samples=len(prior),
                                         baseline_runs=[series[t][1] for t in prior]))
            # Keep legitimate shifts in the rolling baseline so it can adapt.
            series[stamp] = (value, row["run_id"])
        if findings:
            row["value_alerts"] = findings


def describe(f):
    prefix = f"{f['label']} was {f['value']:g} {f['unit']}"
    if f["rule"] == "range":
        return f"{prefix}, outside the configured range of {f['lower']} to {f['upper']} {f['unit']}."
    return (f"{prefix}. The median of {f['samples']} recent observations was "
            f"{f['median']:g} {f['unit']}. The change exceeded {f['limit']} {f['unit']}.")
