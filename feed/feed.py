"""The ESP32s' feed: fetches the outside APIs over HTTPS and serves what the
devices draw over plain HTTP on the LAN, so they need no TLS of their own.

GET /weather -> {"temp_c": 2, "icon": "snow", "rain": "SNOW TILL 15:00",
                 "age_s": 40}
  icon: sun / cloud / rain / snow / storm
  rain: the screen's rain line, in the devices' font (A-Z 0-9 : - / space)
GET /health  -> "ok"

Upstream data is cached for REFRESH_S; a failed refresh serves the last good
data up to MAX_AGE_S, after that 503. Standard library only.
"""

import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LAT = os.environ.get("FEED_LAT", "52.52")
LON = os.environ.get("FEED_LON", "13.405")
PORT = int(os.environ.get("FEED_PORT", "8080"))
REFRESH_S = 10 * 60
MAX_AGE_S = 60 * 60
RAIN_HOURS = 12
RAIN_MIN_PROB = 50

FORECAST_URL = (
    "https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current_weather=true"
    "&hourly=precipitation_probability&forecast_hours={hours}&timezone=Europe%2FBerlin&forecast_days=1"
)
# Nearest DWD station's reading (Bright Sky): near 0 C the forecast says rain
# while the station sees snow (2026-12-11).
STATION_URL = "https://api.brightsky.dev/current_weather?lat={lat}&lon={lon}&tz=Europe%2FBerlin"

# WMO weather codes (Open-Meteo "weathercode") -> icon name.
_ICONS = {
    **dict.fromkeys((0, 1), "sun"),
    **dict.fromkeys((2, 3, 45, 48), "cloud"),
    **dict.fromkeys((51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82), "rain"),
    **dict.fromkeys((71, 73, 75, 77, 85, 86), "snow"),
    **dict.fromkeys((95, 96, 99), "storm"),
}


def rain_window(forecast):
    """(hours until the first wet hour or -1, its "HH:MM", first dry "HH:MM" after it or "")."""
    hourly = forecast["hourly"]
    times, probs = hourly["time"], hourly["precipitation_probability"]
    if not times or len(times) != len(probs):
        raise ValueError("hourly arrays missing or differ in length")
    start = -1
    for i, (t, p) in enumerate(zip(times, probs)):
        wet = p is not None and p >= RAIN_MIN_PROB
        if start < 0 and wet:
            start = i
        elif start >= 0 and not wet:
            return start, times[start][11:16], t[11:16]
    return start, times[start][11:16] if start >= 0 else "", ""


def station_condition(station):
    """The station's condition ("snow", "rain", ...) or None."""
    return (station or {}).get("weather", {}).get("condition")


def weather_view(forecast, station):
    """What the screens show, from the two upstream responses (station may be None)."""
    current = forecast["current_weather"]
    cond = station_condition(station)
    start, wet_from, wet_until = rain_window(forecast)
    # The station only words what falls now; later hours are the forecast's,
    # which can't tell rain from snow near 0 C.
    word = {"snow": "SNOW", "sleet": "SLEET"}.get(cond, "RAIN") if start == 0 else "RAIN"
    if start < 0:
        rain = f"NO RAIN {RAIN_HOURS}H"
    elif start > 0:
        rain = f"RAIN {wet_from}"
    elif wet_until:
        rain = f"{word} TILL {wet_until}"
    else:
        rain = f"{word} NEXT {RAIN_HOURS}H"
    icon = "snow" if cond == "snow" else _ICONS.get(int(current["weathercode"]), "cloud")
    return {"temp_c": round(current["temperature"]), "icon": icon, "rain": rain}


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "esp32-home-feed"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


class Cache:
    def __init__(self, fetch=_get_json, now=time.time):
        self._fetch, self._now = fetch, now
        self._lock = threading.Lock()
        self._view, self._at, self._tried = None, 0.0, 0.0

    def weather(self):
        """(view with age_s, or None when there is nothing fresh enough)."""
        with self._lock:
            now = self._now()
            if now - self._tried >= REFRESH_S or self._view is None and now - self._tried >= 30:
                self._tried = now
                try:
                    forecast = self._fetch(FORECAST_URL.format(lat=LAT, lon=LON, hours=RAIN_HOURS))
                    try:
                        station = self._fetch(STATION_URL.format(lat=LAT, lon=LON))
                    except Exception as e:  # the forecast alone still makes a view
                        print(f"station failed: {e}", file=sys.stderr)
                        station = None
                    self._view, self._at = weather_view(forecast, station), now
                    print(f"weather: {self._view}", file=sys.stderr)
                except Exception as e:
                    print(f"forecast failed: {e}", file=sys.stderr)
            if self._view is None or now - self._at > MAX_AGE_S:
                return None
            return {**self._view, "age_s": int(now - self._at)}


CACHE = Cache()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, "ok", "text/plain")
        elif self.path == "/weather":
            view = CACHE.weather()
            if view is None:
                self._send(503, '{"error":"no weather yet"}')
            else:
                self._send(200, json.dumps(view, separators=(",", ":")))
        else:
            self._send(404, '{"error":"not found"}')

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", file=sys.stderr)


if __name__ == "__main__":
    print(f"feed on :{PORT} for {LAT},{LON}", file=sys.stderr)
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
