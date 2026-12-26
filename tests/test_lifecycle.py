from datetime import datetime, timedelta, timezone

from monitoring.lifecycle import observation, project

BASE = datetime(2026,1,1,tzinfo=timezone.utc)


def event(n,city="A",bad=True,**extra):
    row = dict(run_id=str(n),partition_key=city,environment="lab",task="load",
               status="failed" if bad else "success",sqlstate="42703",sql_digest="message",
               started_at=BASE+timedelta(minutes=n),finished_at=BASE+timedelta(minutes=n,seconds=5))
    return observation(dict(row,**extra),{})


def test_recovery_per_partition():
    events=[event(1),event(2,"B",review_id="1"),event(3,bad=False)]
    incident, = project(events)
    assert incident["status"] == "partial" and set(incident["recovered"]) == {"A"}
    events += [event(4,"B",False,environment="live")]
    assert project(events)[0]["status"] == "partial"
    events += [event(5,"B",False)]
    record, = project(reversed(events))
    assert record["status"] == "recovered"
    assert record["end"] - record["opened"] == 240


def test_recurrence_only_after_clean_run():
    items = project([event(1),event(2),event(3,bad=False),event(4)])
    assert not items[1]["previous_id"]
    assert items[2]["previous_id"] == "2"
    assert items[2]["occurrence"] == 2 and items[2]["status"] == "open"


def test_batch_recovery_requires_full_volume():
    rows = [event(1,bad=False,review_signal="volume_anomaly",volume_alert=True),
            event(2,bad=False)]
    assert project(rows)[0]["status"] == "open"
    rows.append(event(3,"B",False,volume=dict(status="normal",counts={"A":1,"B":1})))
    assert project(rows)[0]["status"] == "recovered"


def test_false_alarm_excluded_from_recurrence():
    first = dict(event(1),false_alarm=True)
    items = project([first,event(2,bad=False),event(3)])
    assert items[0]["status"] == "false alarm" and not items[1]["previous_id"]


def test_older_control_and_uncertain_evidence():
    incident, = project([event(1),event(2,bad=False,started_at=BASE)])
    assert incident["status"] == "open"
    assert not project([event(1,sqlstate=None),event(2,bad=False),event(3,sqlstate=None)])[1]["previous_id"]
