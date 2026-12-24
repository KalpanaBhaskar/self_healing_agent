"""Cross-check retrieved facts, without consulting test controls or answer keys."""


def corroborate(evidence, rid):
    records = [e for e in evidence if e["run_id"] == rid]
    def one(source):
        return next((r for r in records if r["source"] == source), None)
    log, raw, sql, quality = map(one, ["prefect_logs","raw_api_response","sql_errors","quality_checks"])
    if not log or not raw or raw["payload"].get("http_status") != 200:
        return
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
                return ("schema_contract_change","load",
                    f'The loader requested {name}, but column {col["position"]} changed to {changed["name"]}. PostgreSQL rejected the insert.',
                    [old,new,sql,log,raw])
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
