"""Integration checks with simulated HTTP and real PostgreSQL. Roll back all fixtures."""
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from requests import Response

from data_platform.datasets.orders import ORDERS
from data_platform.pipeline import connect, run_http


class Integration(unittest.TestCase):
    @patch("data_platform.ingestion.requests.get")
    def test_orders(self, get):
        with connect() as db, db.transaction(force_rollback=True):
            key = str(uuid4())
            order = dict(order_id=key, quantity=3, unit_price_cents=125)

            def send():
                response = Response()
                response.status_code = 200
                response.headers["Content-Type"] = "application/json"
                response._content = json.dumps(order).encode()
                get.return_value = response
                return run_http(db, ORDERS, "demo", "https://example.invalid/orders", {})

            self.assertEqual(send()[1], "loaded")
            self.assertEqual(send()[1], "unchanged")
            del order["quantity"]
            run, outcome = send()
            self.assertEqual(outcome, "rejected")
            self.assertEqual(db.execute("""SELECT data->>'total_cents' FROM processed.records
                WHERE dataset_id='orders' AND record_key=%s""", (key,)).fetchall(), [('375',)])
            self.assertEqual(db.execute("""SELECT count(*) FROM raw.quarantine
                JOIN raw.ingestion_attempts USING(request_id) WHERE run_id=%s""",
                (run,)).fetchone()[0], 1)

    def test_summaries(self):
        with connect() as db, db.transaction(force_rollback=True):
            city = str(uuid4())
            req = db.execute("SELECT request_id FROM processed.weather_readings LIMIT 1").fetchone()[0]
            for hour, temp in [('00:00', 20), ('00:15', 22), ('01:00', 30)]:
                db.execute("""INSERT INTO processed.weather_readings
                    (city,source_time,temperature_c,humidity_pct,precipitation_mm,
                     wind_speed_kmh,request_id,received_at)
                    VALUES (%s,%s,%s,50,0,1,%s,now())""",
                    (city, '2026-01-01T'+hour+'Z', temp, req))
            rows = db.execute("""SELECT period,sample_count,avg_temperature_c
                FROM processed.weather_aggregates WHERE city=%s ORDER BY period,bucket_start""",
                (city,)).fetchall()
            self.assertEqual(rows, [('day', 3, 24), ('hour', 2, 21), ('hour', 1, 30)])


if __name__ == "__main__":
    unittest.main()
