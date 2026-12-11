"""python3 -m unittest discover -s feed  (from the repo root)"""

import json
import os
import unittest

import feed

HERE = os.path.dirname(__file__)


def fixture(name):
    with open(os.path.join(HERE, "fixtures", name)) as f:
        return json.load(f)


def forecast(probs, code=61, temp=2.3):
    times = [f"2026-12-11T{11 + i:02d}:00" for i in range(len(probs))]
    return {
        "current_weather": {"temperature": temp, "weathercode": code},
        "hourly": {"time": times, "precipitation_probability": probs},
    }


SNOW = {"weather": {"condition": "snow"}}
SLEET = {"weather": {"condition": "sleet"}}
RAIN = {"weather": {"condition": "rain"}}


class WeatherView(unittest.TestCase):
    def test_real_dry_day(self):
        v = feed.weather_view(fixture("weather_ok.json"), None)
        self.assertEqual(v, {"temp_c": 14, "icon": "cloud", "rain": "NO RAIN 12H"})

    def test_real_station_snow(self):
        self.assertEqual(feed.station_condition(fixture("station_snow.json")), "snow")

    def test_2026_12_11_forecast_rain_station_snow(self):
        # Seen that morning: Open-Meteo code 61 at 2.3 C, Tempelhof "snow".
        v = feed.weather_view(forecast([88, 85, 78, 53, 43, 35]), SNOW)
        self.assertEqual(v, {"temp_c": 2, "icon": "snow", "rain": "SNOW TILL 15:00"})

    def test_station_rain_keeps_rain(self):
        v = feed.weather_view(forecast([88, 40]), RAIN)
        self.assertEqual(v["rain"], "RAIN TILL 12:00")
        self.assertEqual(v["icon"], "rain")

    def test_sleet_and_wet_to_the_end(self):
        v = feed.weather_view(forecast([60, 70, 80]), SLEET)
        self.assertEqual(v["rain"], "SLEET NEXT 12H")

    def test_later_rain_is_the_forecasts_word(self):
        v = feed.weather_view(forecast([10, 20, 60, 70]), SNOW)
        self.assertEqual(v["rain"], "RAIN 13:00")

    def test_no_station(self):
        v = feed.weather_view(forecast([88, 10]), None)
        self.assertEqual(v["rain"], "RAIN TILL 12:00")

    def test_null_hour_counts_as_dry(self):
        v = feed.weather_view(forecast([None, 60, None]), None)
        self.assertEqual(v["rain"], "RAIN 12:00")

    def test_negative_temperature_rounds(self):
        self.assertEqual(feed.weather_view(forecast([0], code=0, temp=-2.6), None)["temp_c"], -3)

    def test_bad_hourly_raises(self):
        f = forecast([10, 20])
        f["hourly"]["time"].pop()
        with self.assertRaises(ValueError):
            feed.weather_view(f, None)


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.t = 1000.0
        self.calls = []
        self.fail = set()

        def fetch(url):
            kind = "station" if "brightsky" in url else "forecast"
            self.calls.append(kind)
            if kind in self.fail:
                raise OSError(kind + " down")
            return SNOW if kind == "station" else forecast([88, 10])

        self.cache = feed.Cache(fetch=fetch, now=lambda: self.t)

    def test_cached_between_refreshes(self):
        self.assertEqual(self.cache.weather()["rain"], "SNOW TILL 12:00")
        self.t += feed.REFRESH_S - 1
        self.assertEqual(self.cache.weather()["age_s"], feed.REFRESH_S - 1)
        self.assertEqual(self.calls, ["forecast", "station"])

    def test_station_down_still_serves(self):
        self.fail.add("station")
        self.assertEqual(self.cache.weather()["rain"], "RAIN TILL 12:00")

    def test_failed_refresh_serves_old_then_gives_up(self):
        self.cache.weather()
        self.fail.add("forecast")
        self.t += feed.REFRESH_S
        self.assertIsNotNone(self.cache.weather())
        self.t += feed.MAX_AGE_S
        self.assertIsNone(self.cache.weather())

    def test_nothing_yet_retries_after_30_s(self):
        self.fail.add("forecast")
        self.assertIsNone(self.cache.weather())
        self.t += 10
        self.cache.weather()
        self.assertEqual(self.calls, ["forecast"])
        self.fail.clear()
        self.t += 30
        self.assertIsNotNone(self.cache.weather())


if __name__ == "__main__":
    unittest.main()
