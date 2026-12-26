from datetime import datetime, timedelta, timezone

import pytest

from monitoring.detector import detect
from monitoring.values import assess_values, describe

RULES = {"amount":dict(label="Amount", unit="kg", min=0, max=100, max_shift=12)}
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def sample(i, value, part="A"):
    stamp = START + timedelta(minutes=i*15)
    return dict(run_id=str(i), partition_key=part, status="success", received_at=stamp,
                observed_at=stamp.isoformat(), reading={"amount":value})


@pytest.mark.parametrize("value,flag", [(0,False),(100,False),(-1,True),(101,True),(None,False),(True,False)])
def test_bounds(value,flag):
    r = sample(0,value)
    assess_values([r], RULES)
    assert bool(r.get("value_alerts")) == flag
    assert [s.signal for s in detect([], [r], [])] == (["value_anomaly"] if flag else [])


def test_shift_and_exclusions():
    runs = [sample(i,30) for i in range(5)]
    runs.extend([sample(5,3500),sample(6,90,"B"),sample(7,43)])
    assess_values(list(reversed(runs)), RULES)
    assert runs[5]["value_alerts"][0]["rule"] == "range"
    assert "value_alerts" not in runs[6]
    alert = runs[-1]["value_alerts"][0]
    assert alert["median"] == 30 and alert["samples"] == 5
    assert "43 kg" in describe(alert)


def test_no_repeated_or_old_baselines():
    runs = [sample(0,10) for _ in range(5)]+[sample(1,40)]
    assess_values(runs, RULES)
    assert not runs[-1].get("value_alerts")
    runs = [sample(i,10) for i in range(5)] + [sample(40,50)]
    assess_values(runs, RULES)
    assert not runs[-1].get("value_alerts")


def test_failed_validation_keeps_existing_route():
    r = dict(sample(1,1000),status="failed")
    assess_values([r], RULES)
    assert [s.signal for s in detect([], [r], [])] == ["task_failure"]
