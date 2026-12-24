"""Preserve the detailed LangGraph report alongside the original reviewer contract."""
def compatible(p):
    r = p["rca"]
    hypotheses = r["supporting_hypotheses"] + r["rejected_hypotheses"]
    return dict(p,
        incident=dict(id=p["incident_id"], real=not p["is_false_alarm"], domain=p["domain"],
                      severity=p["severity"],severity_reason=p["severity_justification"],
                      first_component=p["first_affected_component"],grouped_alerts=p["grouped_alerts"]),
        summary=dict(what=p["symptom"],why=p["root_cause"],change=p["immediate_failure"] if "immediate_failure" in p else r["immediate_failure"],
                     confidence=p["confidence"]),
        hypotheses=[dict(h,id=h.get("id",str(i)),claim=h.get("statement","")) for i,h in enumerate(hypotheses,1)],
        loops=[{"round":i+1} for i in range(p["usage"].get("investigation_rounds",0))],
        flags=dict(security=p["security_flags"],injection_attempts=[f for f in p["security_flags"] if "injection" in str(f).lower()],masked_fields=None), decision=dict(status="PENDING",by=None,comment=None),
        remediation=dict(type="review",target=p["first_affected_component"],patch="",status="PROPOSED_NOT_APPLIED",
                         risks=[],impacted=p["affected_consumers"],validation=[],rollback=[]))
