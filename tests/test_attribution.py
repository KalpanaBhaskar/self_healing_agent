from agent.attribution import attribute


def verdict(candidate="b", verified=True, truncated=False, base="a", sql=False, alarm=False):
    pair = dict(repository="repo", deployed_sha="c", base_sha=base)
    frame = dict(path="mapping.py", function="lookup", line=2)
    files = [frame["path"]]
    items = dict(
        deployment_metadata=pair,
        git_changes=dict(pair, files=files),
        git_diff=dict(pair, files=files, truncated=truncated),
        prefect_logs=dict(application_frame=frame),
        code_location=dict(pair, **frame, introducing_sha=candidate,
                           compared_commits=["c", "b", "a"], requested_path=["field"],
                           sql_reference_changed=sql),
        sql_errors=dict(sqlstate="42703"),
    )
    evidence = [dict(source=k, payload=v, evidence_id=k, run_id="run") for k,v in items.items()]
    finding = None if sql else ("framework_app_code_defect", None, None, [])
    return attribute(evidence, "run", finding, verified, alarm)


def test_earlier_commit():
    result = verdict()
    assert result["status"] == "confirmed"
    assert result["responsible_sha"] == "b"


def test_weak_or_incomplete_evidence():
    for args in [dict(candidate="outside"), dict(candidate=None), dict(verified=False),
                 dict(truncated=True), dict(sql=True), dict(candidate="a")]:
        result = verdict(**args)
        assert result["status"] == "probable"
        assert result["responsible_sha"] is None


def test_no_change_or_missing_revision():
    assert verdict(base="c")["status"] == "unrelated"
    assert verdict(base=None)["status"] == "inconclusive"
    assert verdict(alarm=True)["status"] == "not_applicable"
