from datetime import datetime, timedelta, timezone

import pytest

from monitoring.detector import detect
from monitoring.silent import summarize
from monitoring.volume import measure


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def sample(rid, city="A", value=5, duration=1):
    return dict(run_id=rid, partition_key=city, status="success", accepted_rows=1,
                observed_at=NOW.isoformat(), started_at=NOW, reading={"amount":value},
                finished_at=NOW+timedelta(seconds=duration))


def test_duplicate_replaces_missing_partition():
    a,b = sample("1"),sample("2")
    measure([a,b],["A","B"])
    summarize(b,6)
    assert not b["volume_alert"] and b["volume"]["missing"] == ["B"]
    assert b["duplicates"][0]["run_ids"] == ["1","2"]
    assert b["review_signal"] == "duplicate_delivery"


def test_corrections_and_repeated_polls():
    a,b = sample("1"),sample("2")
    for r in (a,b):
        measure([r],["A"])
        assert not r.get("duplicates")
    for other in (sample("3",value=7),sample("4","B"),
                  dict(sample("5"),observed_at=(NOW+timedelta(minutes=5)).isoformat())):
        measure([a,other],["A","B"])
        assert not other.get("duplicates")


@pytest.mark.parametrize("seconds,expected", [(6,None),(6.1,"slow_run")])
def test_duration(seconds,expected):
    row = sample("1",duration=seconds)
    summarize(row,6)
    assert row.get("review_signal") == expected


def test_single_review_with_all_issues():
    row = dict(sample("1",duration=8), stale=True, source_age_seconds=1500,
               freshness_limit_seconds=1200, value_alerts=[dict(label="Weight",unit="kg",
               rule="range",lower=0,upper=4,value=5)])
    summarize(row,6)
    assert set(row["issues"]) == {"slow_run","stale_data","value_anomaly"}
    signals = detect([], [row], [], now=NOW+timedelta(seconds=10))
    assert [s.signal for s in signals] == ["silent_failure"]


def test_failure_still_routed():
    row = dict(sample("1",duration=60),status="failed")
    summarize(row,6)
    assert [s.signal for s in detect([], [row], [])] == ["task_failure"]
