"""Cross-check retrieved facts, without consulting test controls or answer keys."""


def corroborate(evidence, rid):
    records = [e for e in evidence if e["run_id"] == rid]
    def one(source):
        return next((r for r in records if r["source"] == source), None)
    log, raw, sql, quality = map(one, ["prefect_logs","raw_api_response","sql_errors","quality_checks"])
    if not log or not raw or raw["payload"].get("http_status") != 200:
        return
    location, deployment = one("code_location"), one("deployment_metadata")
    where = location["payload"] if location else {}
    frame = log["payload"].get("application_frame") or {}
    dep = deployment["payload"] if deployment else {}
    linked = (location and deployment and dep.get("deployed_sha")
              and where.get("deployed_sha") == dep["deployed_sha"]
              and where.get("repository") == dep.get("repository")
              and all(where.get(k) and where[k] == frame.get(k) for k in ("path","line","function")))
    schemas = sorted((e for e in records if e["source"] == "schema_history"),
                     key=lambda x: x["payload"]["version"])
    if sql and sql["payload"].get("sqlstate") == "42703" and len(schemas) == 2:
        old,new = schemas
        if sql["payload"]["version"] != new["payload"]["version"]:
            return
        columns = {x["position"]:x for x in new["payload"]["columns"]}
        for col in old["payload"]["columns"]:
            name = col["name"]
            changed = columns.get(col["position"])
            if changed and changed["name"] != name and f'"{name}"' in sql["payload"]["message"] and name in log["payload"]["log_text"]:
                support = [old,new,sql,log,raw]
                cause = f'The loader requested {name}, but column {col["position"]} changed to {changed["name"]}. PostgreSQL rejected the insert.'
                if linked and where.get("column") == name and where.get("sql_source_line"):
                    cause += f' The SQL references {name} in {where["path"]}:{where["sql_source_line"]} ({where["function"]}).'
                    support.extend([location,deployment])
                return "schema_contract_change","load",cause,support
    if quality and quality["payload"].get("outcome") == "rejected":
        copy = raw["payload"].get("validation_copy")
        original = raw["payload"].get("body")
        for err in quality["payload"].get("errors", []):
            field = err.get("field","")
            def present(obj):
                for part in field.split("."):
                    if not isinstance(obj,dict) or part not in obj:
                        return False
                    obj = obj[part]
                return True
            if copy and field and err.get("rule") == "missing" and present(original) and not present(copy):
                return ("data_quality_source_anomaly","validate",
                    f'The API returned {field}, but the copy sent to validation lacked that field. Validation stopped the load.',
                    [raw,quality,log])
    # A changed lookup is evidence only when its exact receiver path agrees
    # with both HTTP bodies and the exception, and its baseline is verified.
    if not linked or sql or (quality and quality["payload"].get("outcome") == "rejected"):
        return
    base = dep.get("base_sha")
    old, new = where.get("previous_path"), where.get("requested_path")
    if (not old or not new or old[:-1] != new[:-1] or old == new
            or new[-1] != frame.get("missing_key") or not base or base == dep["deployed_sha"]
            or where.get("base_sha") != base or not dep.get("baseline_run_id")):
        return
    previous = next((e for e in evidence if e["run_id"] == dep["baseline_run_id"]
                     and e["source"] == "raw_api_response"), None)
    change = one("git_diff")
    if not change or not previous:
        return
    delta = change["payload"]
    if (delta.get("base_sha") != base or delta.get("deployed_sha") != dep["deployed_sha"]
            or where["path"] not in delta.get("files", [])):
        return
    for record in (raw, previous):
        payload = record["payload"]
        if payload.get("http_status") != 200:
            return
        obj = payload.get("body")
        for key in old[:-1]:
            if not isinstance(obj,dict):
                return
            obj = obj.get(key)
        if not isinstance(obj,dict) or old[-1] not in obj or new[-1] in obj:
            return
    cause = (f'{where["function"]} in {where["path"]}:{where["line"]} changed its lookup '
             f'from {".".join(old)} to {".".join(new)}. Both responses contain the earlier '
             'field and lack the requested one. The deployed lookup raised KeyError.')
    return "framework_app_code_defect","transform",cause,[log,location,deployment,change,raw,previous]
