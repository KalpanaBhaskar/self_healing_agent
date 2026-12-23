"""Explicit local demo. Retains one marked rejection and one replay check."""
import json

from data_platform.weather import connect, process


def readings(db):
    return db.execute("SELECT * FROM processed.weather_readings ORDER BY city, source_time").fetchall()


with connect() as db, db.transaction():
    rid, req, body = db.execute("""
        SELECT a.run_id, w.request_id, p.body FROM processed.weather_readings w
        JOIN raw.source_payloads p USING(request_id)
        JOIN raw.ingestion_attempts a USING(request_id)
        ORDER BY w.loaded_at DESC LIMIT 1""").fetchone()
    before = readings(db)
    assert process(db, rid) == "unchanged"
    copy = json.loads(body)
    del copy["current"]["relative_humidity_2m"]
    assert process(db, rid, test_body=json.dumps(copy).encode()) == "rejected"
    assert db.execute("""SELECT reason FROM raw.quarantine q
        JOIN observability.quality_checks c USING(check_id)
        WHERE q.request_id=%s AND c.test_copy ORDER BY checked_at DESC LIMIT 1""",
        (req,)).fetchone()[0] == [{"field": "current.relative_humidity_2m", "rule": "missing"}]
    assert db.execute("SELECT body FROM raw.source_payloads WHERE request_id=%s",
                      (req,)).fetchone()[0] == body
    assert readings(db) == before
    print("Original bytes and processed readings unchanged:", len(before))
    print(before[0][:6])
