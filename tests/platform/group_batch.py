"""Exercise the same active schema change across three independent Prefect flows."""
from concurrent.futures import ThreadPoolExecutor
import os
from data_platform.lab_flow import lab
from data_platform.weather import CITIES

if os.getenv("PLATFORM_HOST") != "labdb":
    raise RuntimeError("Lab only")


def check(city):
    state = lab(city, return_state=True)
    if not state.is_failed():
        raise RuntimeError("Expected the lab load to fail")
    return state.state_details.flow_run_id


with ThreadPoolExecutor(max_workers=3) as workers:
    for run in workers.map(check, list(CITIES)[:3]):
        print("Member", run, flush=True)
