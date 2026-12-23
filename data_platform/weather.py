"""Multi-city manual ingestion and database readback."""
import argparse
import hashlib
import json
from pathlib import Path

from .pipeline import Dataset, connect, process_saved, run_http
from .datasets.weather import Weather, load_weather

WEATHER = Dataset("weather", Weather, load_weather)
CITIES = json.loads((Path(__file__).parent / "datasets/cities.json").read_text())

URL = "https://api.open-meteo.com/v1/forecast"
PARAMS = dict(timezone="UTC",
              current="temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m")


def show(db, run, city):
    row = db.execute("""SELECT r.run_id, a.http_status, a.duration_ms, p.received_at,
                               p.body, p.checksum
        FROM observability.runs r JOIN raw.ingestion_attempts a USING(run_id)
        JOIN raw.source_payloads p USING(request_id)
        WHERE r.dataset_id='weather' AND r.partition_key=%s AND r.status='success'
          AND a.http_status BETWEEN 200 AND 299 AND (%s::text IS NULL OR r.run_id=%s)
        ORDER BY p.received_at DESC LIMIT 1""", (city, run, run)).fetchone()
    if not row:
        raise LookupError(f"No successful {city} response stored yet.")
    rid, status, ms, received, body, checksum = row
    if hashlib.sha256(body).hexdigest() != checksum:
        raise ValueError("Stored payload checksum mismatch")
    print(f"{city} | {rid} | HTTP {status} | {ms} ms | saved {received}")
    print(f"Verified {len(body)} bytes in PostgreSQL (SHA-256 OK)")
    payload = json.loads(body)
    print(json.dumps({k: payload[k] for k in ('timezone','current','current_units')}, indent=2))


def process(db, run, *, test_body=None):
    return process_saved(db, run, WEATHER, test_body=test_body)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--latest', action='store_true', help='Only read the last saved response')
    mode.add_argument('--backfill', action='store_true', help='Process saved fetch-only runs')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--city', choices=CITIES, default='Chennai')
    selection.add_argument('--all', action='store_true', help='Run every configured city')
    args = parser.parse_args()
    with connect() as db:
        if args.backfill:
            rows = db.execute("""SELECT run_id FROM observability.runs
                WHERE dataset_id='weather' AND task='fetch' AND status='success'
                ORDER BY started_at""").fetchall()
            for (rid,) in rows:
                process(db, rid)
            print("Processed saved runs:", len(rows))
            return
        if args.latest:
            db.execute("SET default_transaction_read_only = on")
        failures = []
        for city in (CITIES if args.all else [args.city]):
            try:
                run = None
                if not args.latest:
                    lat, lon = CITIES[city]
                    run, result = run_http(db, WEATHER, city, URL,
                                           dict(PARAMS, latitude=lat, longitude=lon))
                    if result in ("fetch failed", "rejected"):
                        failures.append(city)
                        continue
                show(db, run, city)
            except Exception as exc:
                print(city, type(exc).__name__, str(exc))
                failures.append(city)
        if failures:
            raise SystemExit("Failed cities: " + ", ".join(failures))


if __name__ == '__main__':
    main()
