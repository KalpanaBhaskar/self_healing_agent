"""Run a dataset contract against a saved payload and record the decision."""
from uuid import uuid4

from psycopg.types.json import Jsonb
from pydantic import ValidationError


def validate_saved(db, request_id, contract, load, *, test_body=None):
    with db.transaction():
        body, received, partition = db.execute("""
            SELECT p.body,p.received_at,r.partition_key FROM raw.source_payloads p
            JOIN raw.ingestion_attempts a USING(request_id)
            JOIN observability.runs r USING(run_id) WHERE request_id=%s
        """, (request_id,)).fetchone()
        test = test_body is not None
        check = uuid4()
        errors = []
        try:
            parsed = contract.model_validate_json(test_body if test else body,
                                                  context={"received": received})
        except ValidationError as exc:
            errors = [{"field": ".".join(map(str, e["loc"])), "rule": e["type"]}
                      for e in exc.errors(include_input=False)]
        db.execute("""INSERT INTO observability.quality_checks
            (check_id,request_id,test_copy,outcome,errors) VALUES (%s,%s,%s,%s,%s)""",
            (check, request_id, test, "rejected" if errors else "passed", Jsonb(errors)))
        if errors:
            db.execute("""INSERT INTO raw.quarantine
                (check_id,request_id,reason,test_body) VALUES (%s,%s,%s,%s)""",
                (check, request_id, Jsonb(errors), test_body))
            return "rejected", errors
        if test:
            return "test passed", []
        changed = load(db, partition, parsed, request_id, received)
        return ("loaded" if changed else "unchanged"), []
