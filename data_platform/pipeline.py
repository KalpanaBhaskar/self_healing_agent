"""Shared HTTP JSON pipeline for datasets with a validation contract and loader."""
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import psycopg
from dotenv import dotenv_values
from pydantic import BaseModel

from .ingestion import capture
from .validation import validate_saved


@dataclass(frozen=True)
class Dataset:
    name: str
    contract: type[BaseModel]
    load: Callable


def run_http(db, dataset, partition, url, params):
    run, ok = capture(db, dataset.name, partition, url, params)
    if not ok:
        return run, "fetch failed"
    return run, process_saved(db, run, dataset)


def process_saved(db, run, dataset, *, test_body=None):
    try:
        with db.transaction():
            return _process(db, run, dataset, test_body)
    except Exception:
        if test_body is None:
            db.execute("""UPDATE observability.runs SET status='failed',task='process',finished_at=now()
                          WHERE run_id=%s AND dataset_id=%s AND task='fetch'""", (run, dataset.name))
        raise


def _process(db, run, dataset, test_body):
    request_id, = db.execute("""SELECT a.request_id FROM raw.ingestion_attempts a
        JOIN raw.source_payloads p USING(request_id)
        JOIN observability.runs r USING(run_id)
        WHERE a.run_id=%s AND a.http_status BETWEEN 200 AND 299
          AND r.dataset_id=%s ORDER BY a.attempt DESC LIMIT 1""", (run, dataset.name)).fetchone()
    result, errors = validate_saved(db, request_id, dataset.contract, dataset.load, test_body=test_body)
    if test_body is None:
        db.execute("""UPDATE observability.runs SET status=%s,task=%s,finished_at=now()
            WHERE run_id=%s AND task='fetch'""",
            ('failed' if errors else 'success', 'validate' if errors else 'load', run))
    print(run, result, errors or "")
    return result


def connect():
    password = os.getenv('PLATFORM_WRITER') or dotenv_values(Path(__file__).with_name('.env'))['PLATFORM_WRITER']
    return psycopg.connect(host=os.getenv('PLATFORM_HOST','127.0.0.1'),
                          port=int(os.getenv('PLATFORM_PORT','55432')), dbname='platform',
                          user='pipeline_writer', password=password, autocommit=True,
                          connect_timeout=5)
