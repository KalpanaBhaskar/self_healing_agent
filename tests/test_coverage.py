import json
from pathlib import Path

import pytest

from level2.coverage import coverage, render


@pytest.fixture
def sample(tmp_path):
    p = json.loads(Path("level2/platform/examples/confirmed.json").read_text())
    r = p["ctx"]["report"]
    rid = r["run_id"]
    r.update(usage=dict(model_provider="groq",llm_calls=2,total_tokens=130),
             evidence_ids=[r["evidence"][0]["evidence_id"]],environment="postgres-lab",
             failure_class="sql_transformation_error")
    p["advice"]["metadata"] = dict(tools_used=["groq_chat_completions"],error=None,
                                  token_usage=dict(total_tokens=100),verification_passed=True)
    (tmp_path/"drills").mkdir()
    (tmp_path/"drills"/(rid+".json")).write_text(json.dumps(dict(run_id=rid,case="query")))
    (tmp_path/"level2").mkdir()
    (tmp_path/(rid+"_trace.jsonl")).write_text('{"event_type":"triage"}')
    path = tmp_path/"level2"/(rid+"_level2_v1_approval_package.json")
    path.with_suffix(".html").write_text("report")
    return p,path


def test_valid_review(tmp_path,sample):
    p,path = sample
    path.write_text(json.dumps(p))
    assert "1 of 9" in render(tmp_path)
    assert coverage(tmp_path)[0]["sql_transformation_error"]["tokens"] == 230


@pytest.mark.parametrize("fault",["mismatch","simulated","no_usage","unverified","applied","missing_export"])
def test_no_false_pass(tmp_path,sample,fault):
    p,path = sample
    r = p["ctx"]["report"]
    if fault == "mismatch":
        r["failure_class"] = "infra_config_change"
    elif fault == "simulated":
        r["usage"]["model_provider"] = "simulated"
    elif fault == "no_usage":
        p["advice"]["metadata"]["token_usage"]["total_tokens"] = 0
    elif fault == "unverified":
        p["advice"]["metadata"]["verification_passed"] = False
    elif fault == "applied":
        p["applied"] = True
    else:
        path.with_suffix(".html").unlink()
    path.write_text(json.dumps(p))
    assert not coverage(tmp_path)[0]
