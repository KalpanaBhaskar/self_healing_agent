from datetime import datetime, timedelta, timezone
import json

import pytest
from monitoring.volume import lab_batches, scheduled_batches, measure
from monitoring.detector import detect

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def batch(n):
    return [dict(run_id=str(i), status="success", partition_key="ABC"[i%3],
                 accepted_rows=1, scheduled_at=START+timedelta(seconds=i),
                 finished_at=START+timedelta(seconds=20+i)) for i in range(n)]


@pytest.mark.parametrize("n,status", [(2,"drop"), (3,"normal"), (4,"spike")])
def test_lab(tmp_path, n, status):
    runs = batch(n)
    ids = [r["run_id"] for r in runs]
    (tmp_path/(ids[-1]+".json")).write_text(json.dumps(ids))
    lab_batches(runs, tmp_path, "ABC")
    assert runs[-1]["volume"]["status"] == status
    signals = detect([], runs, [], now=START+timedelta(seconds=120))
    assert [s.signal for s in signals] == ([] if n == 3 else ["volume_anomaly"])


def test_wait_and_cutoff():
    runs = batch(3)
    runs[-1]["finished_at"] = START+timedelta(seconds=125)
    scheduled_batches(runs, "ABC", START+timedelta(seconds=119), START)
    assert not any(r.get("volume") for r in runs)
    scheduled_batches(runs, "ABC", START+timedelta(seconds=130), START)
    assert runs[1]["volume"]["missing"] == ["C"]


def test_separate_windows():
    runs = batch(3)
    later = batch(2)
    for r in later:
        r["run_id"] += "b"
        for key in ("scheduled_at", "finished_at"):
            r[key] += timedelta(minutes=5)
    scheduled_batches(runs+later, "ABC", START+timedelta(minutes=8), START)
    assert runs[-1]["volume"]["status"] == "normal"
    assert later[-1]["volume"]["actual"] == 2


def test_unchanged_and_failed():
    rows = batch(3)
    rows[0]["changed_rows"] = 0
    rows[2]["status"] = "failed"
    measure(rows, "ABC")
    assert rows[1]["volume"]["actual"] == 2
    assert "volume" not in rows[2]
