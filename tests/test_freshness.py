from datetime import datetime, timezone

import pytest

from monitoring.detector import DetectorConfig, detect
from monitoring.freshness import assess


@pytest.mark.parametrize("observed,expected", [
    ("2026-01-01T11:40", False), ("2026-01-01T11:39:59Z", True),
    ("2026-01-01T17:10:00+05:30", False), ("2026-01-01T11:59", False),
    (None, None), ("invalid", None),
])
def test_receipt_time(observed, expected):
    row = dict(run_id="test", status="success", partition_key="site", task="load",
               received_at=datetime(2026, 1, 1, 12, tzinfo=timezone.utc), observed_at=observed)
    assess(row, 1200)
    assert row.get("stale") is expected
    signals = detect([], [row], [], config=DetectorConfig(source_stale_seconds=1200))
    assert [s.signal for s in signals] == (["stale_data"] if expected else [])


def test_failed_run_keeps_failure():
    row = dict(run_id="bad", status="failed", partition_key="site", task="load",
               received_at=datetime(2026, 1, 1, 12, tzinfo=timezone.utc), observed_at="2026-01-01T11:35")
    assess(row, 1200)
    assert [s.signal for s in detect([], [row], [])] == ["task_failure"]
