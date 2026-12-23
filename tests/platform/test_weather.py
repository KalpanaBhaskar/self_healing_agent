import json
import unittest
from datetime import datetime, timezone

from pydantic import ValidationError
from data_platform.datasets.weather import Weather


class WeatherTests(unittest.TestCase):
    def test_contract(self):
        sample = dict(utc_offset_seconds=0,
                      current_units=dict(time="iso8601", temperature_2m="°C",
                                         relative_humidity_2m="%", precipitation="mm",
                                         wind_speed_10m="km/h"),
                      current=dict(time="2026-12-23T11:45", temperature_2m=26,
                                   relative_humidity_2m=56, precipitation=0, wind_speed_10m=11))
        context = {"received": datetime(2026, 12, 23, 12, tzinfo=timezone.utc)}
        self.assertEqual(Weather.model_validate_json(json.dumps(sample), context=context)
                         .current.precipitation, 0)
        for group, key, value in [
            ("current", "temperature_2m", "26"),
            ("current", "temperature_2m", "abc"),
            ("current", "relative_humidity_2m", 150),
            ("current", "wind_speed_10m", None),
            ("current", "precipitation", -1),
            ("current_units", "temperature_2m", "°F"),
            ("current", "time", "2026-12-23T11:29"),
            ("current", "time", "2026-12-23T12:10"),
        ]:
            with self.subTest(key=key, value=value), self.assertRaises(ValidationError):
                modified = {**sample, group: {**sample[group], key: value}}
                Weather.model_validate_json(json.dumps(modified), context=context)
