"""The ESP32s' feed: fetches the outside APIs over HTTPS and serves what the
devices draw over plain HTTP on the LAN, so they need no TLS of their own.

GET /clock -> one small JSON for the flip clock, each block null when its
  source has nothing fresh enough:
  {"weather": {"temp_c": 2, "icon": "snow", "rain": "SNOW TILL 15:00", "age_s": 40},
   "air": {"aqi": 23, "aqi_label": "FAIR", "pollen": "BIRCH LOW", "age_s": 40},
   "alerts": {"count": 2, "started": true, "severity": 2, "event": "HEAVY RAIN",
              "onset": "14:00", "age_s": 40}}
  icon: sun / cloud / rain / snow / storm. Text fields are in the devices'
  font (A-Z 0-9 : - / space). pollen: the strongest type with a level, or "".
  alerts: count 0 = none; else the one worth showing (started beats upcoming,
  then the more severe, then the first listed); severity 1-4 = DWD's yellow,
  orange, red, violet; onset "HH:MM" today, else "DD/MM".
GET /health -> "ok"

Each source is cached for REFRESH_S; a failed refresh serves the last good
data up to MAX_AGE_S. Standard library only.
"""

import datetime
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

AIR_URL = (
    "https://air-quality-api.open-meteo.com/v1/air-quality?latitude={lat}&longitude={lon}"
    "&current=european_aqi,alder_pollen,birch_pollen,grass_pollen,mugwort_pollen,ragweed_pollen"
    "&timezone=Europe%2FBerlin"
)
ALERTS_URL = "https://api.brightsky.dev/alerts?lat={lat}&lon={lon}&tz=Europe%2FBerlin"
POLLEN = ("alder", "birch", "grass", "mugwort", "ragweed")
SEVERITY = {"minor": 1, "moderate": 2, "severe": 3, "extreme": 4}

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


def aqi_label(aqi):
    """The European AQI bands."""
    for top, label in ((20, "GOOD"), (40, "FAIR"), (60, "MODERATE"), (80, "POOR"), (100, "VERY POOR")):
        if aqi <= top:
            return label
    return "EXTREME"


def pollen_level(grains):
    """One rough scale for all types: 1-10 low, 11-50 medium, above 50 high."""
    if grains < 1:
        return None
    return "LOW" if grains <= 10 else "MED" if grains <= 50 else "HIGH"


def air_view(air):
    current = air["current"]
    aqi = round(current["european_aqi"])
    grains = {p: round(current.get(f"{p}_pollen") or 0) for p in POLLEN}
    top = max(POLLEN, key=lambda p: grains[p])
    level = pollen_level(grains[top])
    return {"aqi": aqi, "aqi_label": aqi_label(aqi), "pollen": f"{top.upper()} {level}" if level else ""}


def alerts_view(alerts, now_local):
    """now_local: local time "YYYY-MM-DDTHH:MM"; onsets compare as strings (same tz)."""
    best, count = None, 0
    for a in alerts["alerts"]:
        if a.get("status") != "actual" or a.get("response_type") == "allclear":
            continue
        onset = a.get("onset") or ""
        started = onset[:16] <= now_local
        severity = SEVERITY.get(a.get("severity"), 1)
        count += 1
        if best is None or (started, severity) > (best["started"], best["severity"]):
            if len(onset) < 16:
                shown = ""
            elif onset[:10] == now_local[:10]:
                shown = onset[11:16]
            else:
                shown = f"{onset[8:10]}/{onset[5:7]}"
            best = {"started": started, "severity": severity,
                    "event": (a.get("event_en") or "").upper()[:23], "onset": shown}
    if best is None:
        return {"count": 0, "started": False, "severity": 0, "event": "", "onset": ""}
    return {"count": count, **best}


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "esp32-home-feed"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def _now_local():
    return datetime.datetime.now(datetime.timezone.utc).astimezone(_BERLIN).strftime("%Y-%m-%dT%H:%M")


try:
    from zoneinfo import ZoneInfo

    _BERLIN = ZoneInfo("Europe/Berlin")
except Exception:  # no tz database: the container's local time
    _BERLIN = None


class Source:
    """One cached upstream view: build() fetches and returns it, or raises."""

    def __init__(self, name, build, now=time.time):
        self.name, self._build, self._now = name, build, now
        self._lock = threading.Lock()
        self._view, self._at, self._tried = None, 0.0, 0.0

    def get(self):
        """The view with age_s, or None when there is nothing fresh enough."""
        with self._lock:
            now = self._now()
            if now - self._tried >= REFRESH_S or self._view is None and now - self._tried >= 30:
                self._tried = now
                try:
                    self._view, self._at = self._build(), now
                    print(f"{self.name}: {self._view}", file=sys.stderr)
                except Exception as e:
                    print(f"{self.name} failed: {e!r}", file=sys.stderr)
            if self._view is None or now - self._at > MAX_AGE_S:
                return None
            return {**self._view, "age_s": int(now - self._at)}


def make_sources(fetch=_get_json, now=time.time, now_local=_now_local):
    def weather():
        forecast = fetch(FORECAST_URL.format(lat=LAT, lon=LON, hours=RAIN_HOURS))
        try:
            station = fetch(STATION_URL.format(lat=LAT, lon=LON))
        except Exception as e:  # the forecast alone still makes a view
            print(f"station failed: {e!r}", file=sys.stderr)
            station = None
        return weather_view(forecast, station)

    def air():
        return air_view(fetch(AIR_URL.format(lat=LAT, lon=LON)))

    def alerts():
        return alerts_view(fetch(ALERTS_URL.format(lat=LAT, lon=LON)), now_local())

    return {"weather": Source("weather", weather, now), "air": Source("air", air, now),
            "alerts": Source("alerts", alerts, now)}


SOURCES = make_sources()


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
        elif self.path == "/clock":
            body = {name: src.get() for name, src in SOURCES.items()}
            self._send(200, json.dumps(body, separators=(",", ":")))
        else:
            self._send(404, '{"error":"not found"}')

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", file=sys.stderr)


if __name__ == "__main__":
    print(f"feed on :{PORT} for {LAT},{LON}", file=sys.stderr)

    def keep_warm():  # refreshes in the background, so a request never waits upstream
        while True:
            for src in SOURCES.values():
                src.get()
            time.sleep(30)

    threading.Thread(target=keep_warm, daemon=True).start()
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
