"""Pipe to the lab runner's Python. Synthetic checks always roll back."""
import os
from unittest.mock import patch
from uuid import uuid4

from data_platform.pipeline import connect
from data_platform.telemetry import record_build
from data_platform.weather import WEATHER


def test_history():
    assert os.environ["PLATFORM_HOST"] == "labdb"
    group = "test-" + str(uuid4())
    sha = os.environ["PLATFORM_GIT_HEAD"]
    assert os.environ["PLATFORM_GIT_STATE"] == "clean"
    with connect() as db:
        def add(city="A", status="success", options=None):
            rid = str(uuid4())
            db.execute("""INSERT INTO observability.runs
                (run_id,dataset_id,partition_key,task,status,started_at,finished_at)
                VALUES (%s,%s,%s,'load',%s,clock_timestamp(),clock_timestamp())""",
                (rid,group,city,status))
            with patch.dict(os.environ, options or {}):
                record_build(db, rid, None, {}, WEATHER.contract)
            row = db.execute("""SELECT deployed_sha,baseline_run_id,base_sha
                FROM observability.runs WHERE run_id=%s""",(rid,)).fetchone()
            return rid, row

        with db.transaction(force_rollback=True):
            first, row = add()
            assert row == (sha, None, None)
            assert add("B")[1] == (sha, None, None)
            assert add(status="failed")[1] == (sha, first, sha)
            assert add()[1] == (sha, first, sha)
            for changes in ({"PLATFORM_GIT_STATE":"dirty"}, {"PLATFORM_GIT_HEAD":"0"*40},
                            {"PLATFORM_DEPLOYMENT_ID":str(uuid4())}, {"PLATFORM_HOST":"postgres"}):
                assert add(options=changes)[1] == (None, None, None)
            assert not db.execute("""SELECT has_table_privilege(current_user,
                'observability.deployments','UPDATE')""").fetchone()[0]
        assert db.execute("SELECT count(*) FROM observability.runs WHERE dataset_id=%s",
                          (group,)).fetchone()[0] == 0
    print("PASS: city isolation, failed-run exclusion, unverified IDs, writer access and rollback")


if __name__ == "__main__":
    test_history()
