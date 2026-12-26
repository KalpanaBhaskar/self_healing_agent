from datetime import datetime, timedelta, timezone

from monitoring.grouping import correlate

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def run(n, **extra):
    return dict(dict(run_id=str(n), environment="lab", started_at=BASE,
                     finished_at=BASE+timedelta(seconds=n), status="failed", partition_key="A",
                     task="load", deployed_sha="deploy", sqlstate="42703", sql_digest="detail",
                     schema_version=7), **extra)


def test_persistent_group_and_independent_alert(tmp_path):
    path = tmp_path/"groups"
    first = run(1)
    correlate([first], path, set())
    batch = [run(3,partition_key="C"),run(2,partition_key="B"),run(1),run(4,task="validate")]
    g = correlate(batch, path, {"1"})
    assert list(g) == ["1"]
    assert g["1"]["partitions"] == 3 and g["1"]["severity"] == "low"
    assert [m["run_id"] for m in g["1"]["members"]] == ["1","2","3"]
    assert batch[-1]["review_id"] == "4"
    assert correlate(batch,path,{"1","4"}) == g


def test_no_weak_matches(tmp_path):
    for i,change in enumerate([dict(deployed_sha="new"),dict(schema_version=8),dict(sql_digest="other"),
                               dict(sqlstate=None),dict(deployed_sha=None),dict(environment="live"),
                               dict(dataset_id="other"),dict(task="different")]):
        assert not correlate([run(1),run(2,**change)],tmp_path/str(i),set())


def test_finite_window_and_recovery(tmp_path):
    assert not correlate([run(1),run(602)],tmp_path/"time",set())
    assert not correlate([run(1),run(2,status="success"),run(3)],tmp_path/"recovery",set())


def test_same_symptom_different_observations(tmp_path):
    fields = dict(status="success",review_signal="stale_data",observed_at="old",stale=True,environment="live")
    group = correlate([run(1,**fields),run(2,**fields),run(3,partition_key="B",**fields),
                       run(4,**dict(fields,observed_at="new"))],tmp_path/"signal",set())
    assert group["1"]["severity"] == "high"
    assert len(group["1"]["members"]) == 2


def test_live_spread_and_existing_reports(tmp_path):
    batch = [run(n,environment="live",partition_key=str(n)) for n in range(3)]
    assert not correlate(batch,tmp_path/"old",{"0","1","2"})
    assert correlate(batch,tmp_path/"new",set())["0"]["severity"] == "high"
