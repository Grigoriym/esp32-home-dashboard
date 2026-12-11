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


class AirAndAlerts(unittest.TestCase):
    def test_real_air(self):
        self.assertEqual(feed.air_view(fixture("air_ok.json")), {"aqi": 23, "aqi_label": "FAIR", "pollen": ""})

    def test_strongest_pollen(self):
        air = {"current": {"european_aqi": 71.4, "birch_pollen": 60.2, "grass_pollen": 12, "alder_pollen": None}}
        self.assertEqual(feed.air_view(air), {"aqi": 71, "aqi_label": "POOR", "pollen": "BIRCH HIGH"})

    def test_aqi_bands(self):
        self.assertEqual([feed.aqi_label(a) for a in (20, 21, 60, 100, 101)],
                         ["GOOD", "FAIR", "MODERATE", "VERY POOR", "EXTREME"])

    def test_no_alerts(self):
        v = feed.alerts_view(fixture("alerts_none.json"), "2026-09-25T14:30")
        self.assertEqual(v["count"], 0)

    def test_alerts_as_the_firmware_had_them(self):
        # Same expectations as the clock's old test_alerts_parse.c.
        v = feed.alerts_view(fixture("alerts_warnings.json"), "2026-09-25T14:30")
        self.assertEqual(v, {"count": 3, "started": True, "severity": 2, "event": "HEAVY RAIN", "onset": "14:00"})

    def test_upcoming_only_shows_date_when_not_today(self):
        alerts = {"alerts": [{"status": "actual", "severity": "severe", "event_en": "frost",
                              "onset": "2026-09-27T06:00:00+02:00"}]}
        v = feed.alerts_view(alerts, "2026-09-25T14:30")
        self.assertEqual((v["started"], v["onset"], v["event"]), (False, "27/09", "FROST"))


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.t = 1000.0
        self.calls = []
        self.fail = set()

        def fetch(url):
            kind = ("station" if "current_weather?" in url else "alerts" if "alerts" in url
                    else "air" if "air-quality" in url else "forecast")
            self.calls.append(kind)
            if kind in self.fail:
                raise OSError(kind + " down")
            return {"station": SNOW, "alerts": {"alerts": []}, "forecast": forecast([88, 10]),
                    "air": {"current": {"european_aqi": 30}}}[kind]

        self.src = feed.make_sources(fetch=fetch, now=lambda: self.t, now_local=lambda: "2026-12-11T11:30")

    def test_cached_between_refreshes(self):
        self.assertEqual(self.src["weather"].get()["rain"], "SNOW TILL 12:00")
        self.t += feed.REFRESH_S - 1
        self.assertEqual(self.src["weather"].get()["age_s"], feed.REFRESH_S - 1)
        self.assertEqual(self.calls, ["forecast", "station"])

    def test_station_down_still_serves(self):
        self.fail.add("station")
        self.assertEqual(self.src["weather"].get()["rain"], "RAIN TILL 12:00")

    def test_one_source_down_leaves_the_others(self):
        self.fail.add("air")
        self.assertIsNone(self.src["air"].get())
        self.assertEqual(self.src["alerts"].get()["count"], 0)

    def test_failed_refresh_serves_old_then_gives_up(self):
        self.src["weather"].get()
        self.fail.add("forecast")
        self.t += feed.REFRESH_S
        self.assertIsNotNone(self.src["weather"].get())
        self.t += feed.MAX_AGE_S
        self.assertIsNone(self.src["weather"].get())

    def test_nothing_yet_retries_after_30_s(self):
        self.fail.add("forecast")
        self.assertIsNone(self.src["weather"].get())
        self.t += 10
        self.src["weather"].get()
        self.assertEqual(self.calls, ["forecast"])
        self.fail.clear()
        self.t += 30
        self.assertIsNotNone(self.src["weather"].get())


if __name__ == "__main__":
    unittest.main()
