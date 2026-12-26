"""Operator-only Weather Lab batch. Only membership is exported, no answers."""
import sys
from data_platform.lab_flow import lab
from data_platform.weather import CITIES

cities = list(CITIES)
case = sys.argv[1]
if case == "drop":
    cities = cities[:-2]
elif case == "spike":
    cities.append(cities[0])
elif case == "duplicate":
    # Keep the total constant and replay the exact first reading for the last slot.
    import os
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import requests
    from data_platform import flow
    if os.getenv("PLATFORM_HOST") != "labdb":
        raise RuntimeError("Lab only")
    cities[-1] = cities[0]
    original = flow.URL
    lat, lon = CITIES[cities[0]]
    response = requests.get(original, params=dict(flow.PARAMS, latitude=lat, longitude=lon), timeout=15)
    response.raise_for_status()

    class Replay(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(response.content)

    server = HTTPServer(("127.0.0.1", 0), Replay)
    threading.Thread(target=server.serve_forever, daemon=True).start()
elif case != "normal":
    raise ValueError(case)
for city in cities:
    if case == "duplicate":
        flow.URL = f"http://127.0.0.1:{server.server_port}/replay" if city == cities[0] else original
    state = lab(city, return_state=True)
    if not state.is_completed():
        raise RuntimeError("Incomplete lab batch")
    print("Member", state.state_details.flow_run_id, flush=True)
