from prefect import serve

from data_platform.flow import weather_flow, INTERVAL_SECONDS
from data_platform.weather import CITIES


if __name__ == "__main__":
    deployments = [
        weather_flow.to_deployment(name=city.lower(), parameters={"city": city},
                                   interval=INTERVAL_SECONDS, concurrency_limit=1)
        for city in CITIES
    ]
    serve(*deployments, limit=2, pause_on_shutdown=True)
