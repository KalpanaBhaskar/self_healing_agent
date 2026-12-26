"""Operator-only local replay. Runs inside the disposable lab runner."""
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import sys
import threading
import time

import requests
from data_platform import flow
from data_platform.lab_flow import lab

if os.environ.get("PLATFORM_HOST") != "labdb":
    raise RuntimeError("Lab database required")
lat, lon = flow.CITIES["Chennai"]
response = requests.get(flow.URL, params=dict(flow.PARAMS, latitude=lat, longitude=lon), timeout=15)
response.raise_for_status()
body = response.json()
case = sys.argv[1] if len(sys.argv) > 1 else "stale"
if case in ("value", "combined"):
    body["current"]["temperature_2m"] = 3500.0
    # Separate this synthetic observation from the regular reading.
    body["current"]["time"] = datetime.now(timezone.utc).isoformat()
if case in ("stale", "combined"):
    body["current"]["time"] = (datetime.now(timezone.utc) - timedelta(minutes=25)).strftime("%Y-%m-%dT%H:%M:%S")
elif case not in ("value", "slow"):
    raise ValueError("Unsupported lab case")


class Replay(BaseHTTPRequestHandler):
    def do_GET(self):
        if case in ("slow", "combined"):
            time.sleep(7)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())


with HTTPServer(("127.0.0.1", 0), Replay) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    flow.URL = f"http://127.0.0.1:{server.server_port}/controlled-replay"
    lab()
