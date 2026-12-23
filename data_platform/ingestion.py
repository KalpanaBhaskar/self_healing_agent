"""Capture HTTP responses before interpreting them."""
import hashlib
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from uuid import uuid4

import requests


def retry_delay(value, attempt):
    if not value:
        return 2 ** (attempt - 1)
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 2 ** (attempt - 1)


def capture(db, dataset, partition, url, params, *, run_id=None, on_start=None):
    run = run_id or str(uuid4())
    db.execute("""INSERT INTO observability.runs
        (run_id,dataset_id,partition_key,task,status)
        VALUES (%s,%s,%s,'fetch','running')""", (run, dataset, partition))
    print("Run:", run, flush=True)
    success = False
    try:
        if on_start:
            on_start(db, run)
        for attempt in range(1, 4):
            request_id = str(uuid4())
            start = datetime.now(timezone.utc)
            clock = time.monotonic()
            response = status = error = None
            try:
                response = requests.get(url, params=params, timeout=(3, 10))
                status = response.status_code
                success = 200 <= status < 300 and bool(response.content)
                if not success:
                    error = "empty_body" if 200 <= status < 300 else "http_error"
            except requests.RequestException as exc:
                error = type(exc).__name__
            ms = round((time.monotonic() - clock) * 1000)
            with db.transaction():
                db.execute("""INSERT INTO raw.ingestion_attempts
                    (request_id,run_id,attempt,requested_at,duration_ms,http_status,error_category)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (request_id, run, attempt, start, ms, status, error))
                if response is not None and response.content:
                    body = response.content
                    db.execute("""INSERT INTO raw.source_payloads
                        (request_id,content_type,body,checksum) VALUES (%s,%s,%s,%s)""",
                        (request_id, response.headers.get("Content-Type","application/octet-stream"),
                         body, hashlib.sha256(body).hexdigest()))
            print(f"Attempt {attempt}: HTTP {status}, {ms} ms, {error or 'saved'}")
            if success or attempt == 3 or (status not in (None, 429) and status < 500):
                break
            delay = retry_delay(response.headers.get("Retry-After") if response is not None else None, attempt)
            if delay > 30:
                break
            time.sleep(delay)
    except Exception:
        success = False
        raise
    finally:
        if not success or run_id is None:
            db.execute("""UPDATE observability.runs SET status=%s, finished_at=now()
                          WHERE run_id=%s""", ("success" if success else "failed", run))
    return run, success
