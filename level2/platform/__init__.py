"""Person 1 handoff. This module never performs remediation."""
from copy import deepcopy
import json


def require(ok, message):
    if not ok:
        raise ValueError(message)


def mapping(obj, keys):
    require(isinstance(obj, dict), "Expected a JSON object")
    for key in keys.split():
        require(key in obj, f"Missing {key}")


def text(value):
    return isinstance(value, str) and bool(value.strip())


def strings(values):
    return isinstance(values, list) and all(text(v) for v in values)


def references(obj, ids):
    refs = obj.get("evidence_ids")
    require(strings(refs) and set(refs) <= ids, "Invalid evidence_ids")


def context(report, version=1, review_question=None):
    mapping(report, "incident_id run_id signal")
    ctx = dict(incident_id=report["incident_id"], run_id=report["run_id"],
               version=version, signal=deepcopy(report["signal"]), report=deepcopy(report),
               review_question=review_question)
    validate(ctx)
    return ctx


def validate(ctx, impact=None, advice=None, package=None):
    mapping(ctx, "incident_id run_id version signal report review_question")
    require(type(ctx["version"]) is int and ctx["version"] >= 1, "Invalid version")
    require(ctx["review_question"] is None or text(ctx["review_question"]), "Invalid review_question")
    p = ctx["report"]
    mapping(p, "incident_id run_id signal status evidence applied read_only_enforced")
    mapping(ctx["signal"], "run_id signal")
    require(text(ctx["signal"]["signal"]), "Invalid signal")
    require(ctx["signal"] == p["signal"] and ctx["signal"]["run_id"] == ctx["run_id"], "Signal mismatch")
    for k in ("incident_id","run_id"):
        require(text(ctx[k]) and ctx[k] == p[k], f"Invalid {k}")
    require(p["applied"] is False and p["read_only_enforced"] is True, "Unsafe report")
    require(p["status"] in ("confirmed","uncertain","inconclusive","false_alarm"), "Invalid status")
    require(isinstance(p["evidence"], list), "Invalid evidence")
    ids = set()
    for e in p["evidence"]:
        mapping(e,"evidence_id source payload")
        key = e["evidence_id"]
        require(text(key) and key not in ids, "Duplicate or empty evidence ID")
        ids.add(key)
    for step in p.get("rca",{}).get("causal_chain",[]):
        references(step, ids)
    json.dumps([ctx,impact,advice,package],allow_nan=False)
    if impact is None:
        require(advice is None and package is None,"Missing impact")
        return
    mapping(impact, "timeline upstream downstream affected missing evidence_ids")
    for key in ("timeline","upstream","downstream","affected","missing"):
        require(isinstance(impact[key],list), f"{key} must be a list")
    references(impact, ids)
    for item in impact["affected"]:
        mapping(item,"component status evidence_ids")
        require(text(item["component"]) and item["status"] in ("observed","possible"), "Invalid impact")
        references(item, ids)
        require(item["status"] != "observed" or item["evidence_ids"],"Uncited observed impact")
    if advice is None:
        require(package is None, "Missing advice")
        return
    mapping(advice,"action target proposal rationale risks impact validation rollback evidence_ids applied")
    require(advice["applied"] is False, "Unsafe advice")
    references(advice, ids)
    for key in ("risks","impact","validation"):
        require(strings(advice[key]),f"Invalid {key}")
    for key in ("action","rationale","rollback"):
        require(text(advice[key]),f"Invalid {key}")
    if advice["proposal"] is not None:
        require(bool(advice["target"]) and advice["evidence_ids"], "Unverified change target")
        require(p["status"] != "false_alarm","Change proposed for false alarm")
    if package is not None:
        mapping(package,"ctx impact advice version approval_status applied")
        require(package["applied"] is False, "Unsafe package")
        expected = "not_required_false_alarm" if p["status"]=="false_alarm" else "pending_review"
        require(package["approval_status"] == expected, "Package must stop at human review")
        require(type(package["version"]) is int, "Invalid package version")
        require(package["ctx"] == ctx and package["impact"] == impact and package["advice"] == advice
                and package["version"] == ctx["version"], "Package altered the handoff")


def assemble(ctx, analyze, advise, package):
    """Inject teammates' functions when available. No tool execution or approvals."""
    validate(ctx)
    impact = analyze(deepcopy(ctx))
    mapping(impact,"")
    validate(ctx,impact)
    advice = advise(deepcopy(ctx),deepcopy(impact))
    mapping(advice,"")
    validate(ctx,impact,advice)
    result = package(deepcopy(ctx),deepcopy(impact),deepcopy(advice))
    mapping(result,"")
    validate(ctx,impact,advice,result)
    return result
