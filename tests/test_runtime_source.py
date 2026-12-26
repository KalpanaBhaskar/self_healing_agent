"""Regression checks for Task 1D. Run with pytest in the reviewer image."""
import traceback
from unittest.mock import patch

import pytest

from adapters.git_tools import git_evidence
from adapters.runtime_source import application_frame, locate
from agent.correlation import corroborate

PATH = "data_platform/orders.py"
OLD = 'def convert(data):\n    return data["order"]["amount"]\n'
NEW = OLD.replace("amount", "total")
BASE, HEAD = "a"*40, "b"*40


def frame_for_test():
    # Only this fixed fixture runs, never source read from a repository or a log.
    scope = {}
    exec(compile(NEW, "/app/"+PATH, "exec"), scope)
    try:
        scope["convert"]({"order":{"amount":42}})
    except KeyError:
        return application_frame([dict(level=40,message=traceback.format_exc())])


def sample():
    frame = frame_for_test()
    row = dict(deployed_sha=HEAD, base_sha=BASE, repository="team/shop",
               environment="lab", baseline_run_id="healthy", baseline_verified=True,
               git_state="clean", build_head=HEAD, deployment_id="deploy",image_id="image")
    records = []

    def record(source, payload, rid="incident"):
        records.append(dict(source=source,payload=payload,run_id=rid,evidence_id=source+rid))

    def snapshot(sha, repo):
        return {"files":{PATH:OLD if sha == BASE else NEW}}
    with patch("adapters.git_tools.snapshot",snapshot):
        for name in ("get_deployed_version","get_commit_diff","get_runtime_location"):
            record(*git_evidence(name,{},row,"lab",frame=frame))
    record("prefect_logs",dict(application_frame=frame))
    for rid in ("healthy","incident"):
        record("raw_api_response",dict(http_status=200,body={"order":{"amount":42}}),rid)
    return records


def test_changed_lookup_from_real_exception():
    classification, _, description, support = corroborate(sample(),"incident")
    assert classification == "framework_app_code_defect"
    assert PATH+":2" in description and "order.amount" in description and "order.total" in description
    assert len(support) == 6


@pytest.mark.parametrize("change", ["no_baseline","wrong_sha","source_changed","key_present",
                                   "different_trace","other_file","other_run","validation"])
def test_no_code_claim_on_conflicting_or_incomplete_inputs(change):
    records = sample()
    dep, diff, loc, log, old, raw = [r["payload"] for r in records]
    if change == "no_baseline":
        records.pop(4)
    elif change == "wrong_sha":
        diff["deployed_sha"] = "c"*40
    elif change == "source_changed":
        raw["body"] = {}
    elif change == "key_present":
        old["body"]["order"]["total"] = 7
    elif change == "different_trace":
        log["application_frame"]["line"] = 200
    elif change == "other_file":
        diff["files"] = ["another.py"]
    elif change == "other_run":
        records[2]["run_id"] = "different"
    else:
        records.append(dict(run_id="incident",source="quality_checks",payload={"outcome":"rejected"}))
    assert corroborate(records,"incident") is None


def test_code_change_elsewhere_and_same_revision():
    for prior in (NEW,NEW+"# note\n",NEW.replace("data","record")):
        assert "requested_path" not in locate(frame_for_test(), NEW, prior)


def test_ambiguous_or_untrusted_paths():
    def error(path):
        return dict(level=40,message=f'Traceback (most recent call last):\n  File "/app/{path}", line 2, in convert\nKeyError: "total"\n')
    assert application_frame([error("data_platform/../hidden.py")]) is None
    assert application_frame([error(PATH),error("data_platform/another.py")]) is None
    with pytest.raises(ValueError):
        locate(frame_for_test(),NEW.replace("convert","other"),OLD)


def test_sql_line_and_call_site_are_distinct():
    src = 'def write(db):\n    db.execute("""\n        SELECT qty\n        FROM orders\n    """)\n'
    log = ('Traceback (most recent call last):\n  File "/app/data_platform/shop.py", line 2, in write\n'
           'psycopg.errors.UndefinedColumn: column "qty" does not exist\nLINE 2: SELECT qty')
    frame = application_frame([dict(level=40,message=log)])
    result = locate(frame,src,src)
    assert result["line"] == 2 and result["sql_source_line"] == 3
    assert result["comparison"] == "unchanged file"

@pytest.mark.parametrize("middle,expected", [
    (OLD, HEAD), (NEW, "c"*40), (None, None), (NEW+"# other edit", None)
])
def test_introducing_revision_requires_complete_unique_history(middle, expected):
    mid = "c"*40
    row = dict(deployed_sha=HEAD, base_sha=BASE, repository="team/shop",
               environment="lab", baseline_run_id="healthy", baseline_verified=True,
               git_state="clean", build_head=HEAD, deployment_id="deploy", image_id="image")

    def snapshot(sha, repo):
        if sha == mid and middle is None:
            raise ValueError("No intermediate snapshot")
        return dict(lineage=[HEAD, mid, BASE], files={PATH: {HEAD: NEW, mid: middle, BASE: OLD}[sha]})

    with patch("adapters.git_tools.snapshot", snapshot):
        _, location = git_evidence("get_runtime_location", {}, row, "lab", frame=frame_for_test())
    assert location.get("introducing_sha") == expected
