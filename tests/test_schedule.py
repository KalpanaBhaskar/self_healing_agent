from datetime import datetime, timezone, timedelta

from monitoring.health import warnings_for_schedule


def test_schedule_warnings_only_for_latest_live_runs():
    now = datetime.now(timezone.utc)

    def run(name, minutes, status="success", age=0):
        return dict(environment="live", partition_key=name, status=status,
                    started_at=now-timedelta(minutes=minutes), source_age_seconds=age)

    batch = [run("A", 1), run("A", 35), run("B", 12, "running"), run("C", 19),
             run("D", 2, age=1801), dict(run("E", 50), environment="lab")]
    assert warnings_for_schedule(batch, now) == [
        "B: running over 10 min", "C: schedule stale",
        "D: observation over 30 min old at ingestion"]
