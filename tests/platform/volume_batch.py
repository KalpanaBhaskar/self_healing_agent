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
elif case != "normal":
    raise ValueError(case)
for city in cities:
    state = lab(city, return_state=True)
    if not state.is_completed():
        raise RuntimeError("Incomplete lab batch")
    print("Member", state.state_details.flow_run_id, flush=True)
