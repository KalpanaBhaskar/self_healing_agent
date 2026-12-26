"""Separate attribution of a deployed change from diagnosis of the incident."""


def attribute(evidence, rid, finding, verified, false_alarm=False):
    observed = {e["source"]: e for e in evidence if e["run_id"] == rid}

    def payload(name):
        return observed.get(name, {}).get("payload", {})

    dep = payload("deployment_metadata")
    head, base = dep.get("deployed_sha"), dep.get("base_sha")
    loc = payload("code_location")
    changes = payload("git_changes")

    def decision(status, reason, *sources, commit=None, support=()):
        refs = [observed[s]["evidence_id"] for s in sources if s in observed]
        refs.extend(e["evidence_id"] for e in support)
        return dict(status=status, reason=reason, repository=dep.get("repository"),
                    deployed_sha=head, base_sha=base, responsible_sha=commit,
                    evidence_ids=list(dict.fromkeys(refs)))

    if false_alarm:
        return decision("not_applicable", "No active failure was established.", "prefect_logs")
    if not head or not base:
        return decision("inconclusive", "A verified deployment and healthy revision are both required.",
                        "deployment_metadata")
    if head == base:
        return decision("unrelated", "The same revision previously succeeded. No new Git change was deployed.",
                        "deployment_metadata","git_baseline")
    if changes.get("deployed_sha") != head or changes.get("base_sha") != base:
        return decision("inconclusive", "The verified revisions could not be compared.",
                        "deployment_metadata","git_baseline")
    refs = ("deployment_metadata","git_baseline","git_changes")
    paths = changes.get("files")
    if paths == []:
        return decision("unrelated", "The revisions differ, but the inspected runtime files are identical.", *refs)
    delta = payload("git_diff")
    frame = payload("prefect_logs").get("application_frame") or {}
    linked = (loc.get("path") in (paths or []) and loc.get("deployed_sha") == head
              and loc.get("base_sha") == base and loc.get("repository") == dep.get("repository")
              and all(loc.get(k) and loc[k] == frame.get(k) for k in ("path","function","line"))
              and delta.get("base_sha") == base and delta.get("deployed_sha") == head
              and loc.get("path") in delta.get("files", []))
    if linked:
        refs += ("git_diff","code_location","prefect_logs")
        candidate = loc.get("introducing_sha")
        chain = loc.get("compared_commits") or []
        isolated = (candidate and chain and chain[0] == head and chain[-1] == base
                    and candidate in chain[:-1] and len(set(chain)) == len(chain))
        if (verified and finding and finding[0] == "framework_app_code_defect"
                and isolated and loc.get('requested_path') and not delta.get("truncated")):
            return decision("confirmed", "The deployed lookup changed at the failing line. Both API responses "
                            "contain the previous field and lack the requested one. One revision introduced the edit.",
                            *refs, commit=candidate, support=finding[3])
        if loc.get("requested_path") and finding and finding[0] == "framework_app_code_defect":
            return decision("probable", "The failing lookup changed, but verification or the exact introducing "
                            "revision is incomplete.", *refs, support=finding[3])
        if loc.get("sql_reference_changed") and payload("sql_errors").get("sqlstate") == "42703" and not finding:
            return decision("probable", "A changed SQL line references the rejected column. Verify the "
                            "destination schema before attributing the failure.", *refs, "sql_errors")
    return decision("inconclusive", "File changes were found, but they do not establish which edit caused this failure.", *refs)
