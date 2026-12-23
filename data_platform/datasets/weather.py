from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError


class Units(BaseModel):
    time: Literal["iso8601"]
    temperature_2m: Literal["°C"]
    relative_humidity_2m: Literal["%"]
    precipitation: Literal["mm"]
    wind_speed_10m: Literal["km/h"]


class Reading(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    time: datetime
    temperature_2m: float
    relative_humidity_2m: float = Field(ge=0, le=100)
    precipitation: float = Field(ge=0)
    wind_speed_10m: float = Field(ge=0)

    @field_validator("time")
    @classmethod
    def fresh(cls, value, info: ValidationInfo):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        age = info.context["received"] - value
        if age > timedelta(minutes=30):
            raise PydanticCustomError("stale", "Observation more than 30 minutes old")
        if age < -timedelta(minutes=5):
            raise PydanticCustomError("future", "Observation over 5 minutes ahead")
        return value.astimezone(timezone.utc)


class Weather(BaseModel):
    utc_offset_seconds: Literal[0]
    current_units: Units
    current: Reading


def load_weather(db, city, payload, request_id, received):
    r = payload.current
    return db.execute("""
        INSERT INTO processed.weather_readings AS old
          (city,source_time,temperature_c,humidity_pct,precipitation_mm,wind_speed_kmh,
           request_id,received_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (city,source_time) DO UPDATE SET
          temperature_c=excluded.temperature_c, humidity_pct=excluded.humidity_pct,
          precipitation_mm=excluded.precipitation_mm, wind_speed_kmh=excluded.wind_speed_kmh,
          request_id=excluded.request_id, received_at=excluded.received_at, loaded_at=clock_timestamp()
        WHERE excluded.received_at > old.received_at AND
          (old.temperature_c,old.humidity_pct,old.precipitation_mm,old.wind_speed_kmh)
          IS DISTINCT FROM
          (excluded.temperature_c,excluded.humidity_pct,excluded.precipitation_mm,excluded.wind_speed_kmh)
        """, (city, r.time, r.temperature_2m, r.relative_humidity_2m,
              r.precipitation, r.wind_speed_10m, request_id, received)).rowcount
