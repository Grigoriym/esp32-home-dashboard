#!/usr/bin/env python3
"""Generates dashboards/home.json, the Grafana dashboard. Edit this, not the
JSON, then run it: python3 make_dashboard.py (Grafana reloads the file)."""
import json
import os

DS = {"type": "influxdb", "uid": "influxdb"}

# Devices upload every 60 s: no reading for longer than this = offline.
ONLINE_S = 180

# Tag device= (fixed per board) -> name on the dashboard.
DEVICES = {"desk": "Desk display", "clock": "Flip clock"}
# Tag room= (set per install, METRICS_ROOM) -> name on the dashboard.
ROOMS = {"bedroom": "Bedroom", "office": "Office"}
# Each room's colour: its lines on the graphs and its restart markers.
ROOM_COLORS = {"bedroom": "#5794F2", "office": "#B877D9"}
# Readings from before the room tag (desk display, until 2026-11-27) have no
# room: they were taken in the office. InfluxDB can't re-tag stored points,
# so the room filter maps them there.
ROOM_OF = 'if exists r.room then r.room else "office"'
# Outdoor weather and air quality come from the desk display only.
OUTSIDE_DEVICE = "desk"


def flux(meas, field, agg="mean", empty=False, device=None):
    """empty=True: windows with no data come back as nulls, so a graph can
    break its line while the device was off (see spanNulls in graph()).
    device: only that board's readings, as one series (its points from before
    the room tag and after are separate series otherwise: two lines)."""
    q = ('from(bucket: "desk")\n'
         "  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n"
         f'  |> filter(fn: (r) => r._measurement == "{meas}" and r._field == "{field}")\n')
    if device:
        q += (f'  |> filter(fn: (r) => r.device == "{device}")\n'
              '  |> group(columns: ["_measurement", "_field"])\n'
              '  |> sort(columns: ["_time"])\n')
    return q + f"  |> aggregateWindow(every: v.windowPeriod, fn: {agg}, createEmpty: {str(empty).lower()})"


def outside(meas, field, **kw):
    return flux(meas, field, device=OUTSIDE_DEVICE, **kw)


def rooms(meas, field, agg="mean", empty=False, only=None):
    """One series per room picked in the Room menu (the $room variable),
    whichever board sent it, labelled room=<its name on the dashboard>.
    only: just that room (nothing when it isn't picked)."""
    names = "".join(f'if r.room == "{k}" then "{n}" else ' for k, n in ROOMS.items())
    return ('from(bucket: "desk")\n'
            "  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n"
            f'  |> filter(fn: (r) => r._measurement == "{meas}" and r._field == "{field}")\n'
            f"  |> map(fn: (r) => ({{r with room: {ROOM_OF}}}))\n"
            "  |> filter(fn: (r) => contains(value: r.room, set: ${room:json}))\n"
            + (f'  |> filter(fn: (r) => r.room == "{only}")\n' if only else "")
            + f"  |> map(fn: (r) => ({{r with room: {names}r.room}}))\n"
            '  |> group(columns: ["_measurement", "_field", "room"])\n'
            '  |> sort(columns: ["_time"])\n'
            f"  |> aggregateWindow(every: v.windowPeriod, fn: {agg}, createEmpty: {str(empty).lower()})")


def room_lines(meas, field):
    """Graph series, one per room in its colour: (series, props) for graph()."""
    series = [(n, rooms(meas, field, empty=True, only=k)) for k, n in ROOMS.items()]
    props = {i: [{"id": "color", "value": {"mode": "fixed", "fixedColor": ROOM_COLORS[k]}}]
             for i, k in enumerate(ROOMS)}
    return series, props


def level_of(w, v):
    """Flux expression: the word for value v, the word of the first (upper
    bound, word) in w it is below, else w's top word. Same bounds as the
    colour thresholds, so word and colour always agree."""
    ranges, top = w
    return "".join(f'if {v} < {float(b)} then "{word}" else ' for b, word in ranges) + f'"{top}"'


def words(w):
    """Flux that sets `level` from the last value of `data`."""
    return ('x = data |> last() |> findColumn(fn: (key) => true, column: "_value")\n'
            f'level = if length(arr: x) == 0 then "" else {level_of(w, "x[0]")}')


def room_tile(meas, field, w):
    """A tile query with one series per room, each labelled
    level="<room>: <word for its last value>"."""
    return (f"data = {rooms(meas, field)}\n"
            "lv = data |> last()\n"
            f'  |> map(fn: (r) => ({{room: r.room, level: r.room + ": " + ({level_of(w, "r._value")})}}))\n'
            'join(tables: {d: data, l: lv}, on: ["room"])\n'
            '  |> group(columns: ["_measurement", "_field", "level"])')


def labelled(query, level, prelude=""):
    """A tile query whose series carries a `level` label (the word shown above
    the number, via displayName ${__field.labels.level})."""
    if isinstance(level, tuple):
        level = words(level)
    return (f"{prelude}data = {query}\n{level}\n"
            'data |> set(key: "level", value: level)\n'
            '  |> group(columns: ["_start", "_stop", "_measurement", "_field", "level"])')


# Last 3 h of pressure: newest minus oldest reading. Pressure is the same in
# every room: the desk display's.
PRESSURE_3H_PRELUDE = (
    'raw = from(bucket: "desk")\n'
    "  |> range(start: -3h)\n"
    '  |> filter(fn: (r) => r._measurement == "indoor" and r._field == "pressure_hpa")\n'
    f'  |> filter(fn: (r) => r.device == "{OUTSIDE_DEVICE}")\n'
    '  |> group(columns: ["_measurement", "_field"])\n'
    '  |> sort(columns: ["_time"])\n'
)
PRESSURE_3H = 'union(tables: [raw |> first(), raw |> last()])\n  |> sort(columns: ["_time"])\n  |> difference()'

# Open-Meteo's WMO weather codes, as words.
WEATHER = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Fog",
           51: "Drizzle", 53: "Drizzle", 55: "Drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
           61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
           71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
           80: "Showers", 81: "Showers", 82: "Heavy showers", 85: "Snow showers", 86: "Snow showers",
           95: "Thunderstorm", 96: "Thunderstorm, hail", 99: "Thunderstorm, hail"}
WEATHER_LEVEL = (
    'code = from(bucket: "desk")\n'
    "  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n"
    '  |> filter(fn: (r) => r._measurement == "outdoor" and r._field == "weather_code")\n'
    f'  |> filter(fn: (r) => r.device == "{OUTSIDE_DEVICE}")\n'
    '  |> group(columns: ["_measurement", "_field"])\n'
    "  |> last()\n"
    '  |> findColumn(fn: (key) => true, column: "_value")\n'
    'level = if length(arr: code) == 0 then "" else dict.get(dict: ['
    + ", ".join(f'{k}: "{v}"' for k, v in WEATHER.items())
    + '], key: int(v: code[0]), default: "")'
)

def last_seen(device):
    """Seconds since the device's last upload, labelled with its name while
    online."""
    name = DEVICES[device]
    return (
        'from(bucket: "desk")\n'
        "  |> range(start: -30d)\n"
        f'  |> filter(fn: (r) => r._measurement == "device" and r._field == "uptime_s" and r.device == "{device}")\n'
        '  |> group()\n'
        "  |> last()\n"
        "  |> map(fn: (r) => ({_time: r._time, _value: float(v: int(v: now()) - int(v: r._time)) / 1000000000.0}))\n"
        f'  |> map(fn: (r) => ({{r with level: if r._value < {ONLINE_S}.0 then "{name}" else "{name} off for"}}))\n'
        '  |> group(columns: ["level"])'
    )


def restarts(room):
    """Boot moments of the devices in a room: where a device's uptime drops,
    minus the new uptime. The room is the one the device reported right after
    the boot. No Room menu filter here: Grafana doesn't fill variables into
    annotation queries (the markers vanish); each room's markers have their
    own switch at the top instead."""
    return (
        'from(bucket: "desk")\n'
        "  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n"
        '  |> filter(fn: (r) => r._measurement == "device" and r._field == "uptime_s")\n'
        f"  |> map(fn: (r) => ({{r with room: {ROOM_OF}}}))\n"
        '  |> group(columns: ["device"])\n'
        '  |> sort(columns: ["_time"])\n'
        '  |> duplicate(column: "_value", as: "up")\n'
        "  |> difference()\n"
        f'  |> filter(fn: (r) => r._value < 0.0 and r.room == "{room}")\n'
        "  |> map(fn: (r) => ({_time: time(v: int(v: r._time) - int(v: r.up) * 1000000000), text: "
        + "".join(f'if r.device == "{d}" then "{n} restarted" else ' for d, n in DEVICES.items())
        + '"Restarted"}))'
    )


def pollen(field):
    """Hourly pollen, dropped entirely when it's zero over the whole range."""
    return (f"data = {outside('air', field, agg='max', empty=True)}\n"
            'peak = data |> max() |> findColumn(fn: (key) => true, column: "_value")\n'
            "data |> filter(fn: (r) => length(arr: peak) > 0 and peak[0] > 0.0)")


def steps(base, *pairs):
    """Threshold steps: base colour below the first value, then (value, colour)."""
    return {"mode": "absolute", "steps": [{"color": base, "value": None}]
            + [{"color": c, "value": v} for v, c in pairs]}


_next_id = [0]


def _base(kind, title, targets, overrides, grid, desc, defaults):
    _next_id[0] += 1
    return {"id": _next_id[0], "type": kind, "title": title, "description": desc, "gridPos": grid,
            "datasource": DS, "targets": targets,
            "fieldConfig": {"defaults": defaults, "overrides": overrides}}


def stat(title, query, unit, grid, desc, decimals=0, thresholds=None, level=True, sparkline=True,
         mappings=None):
    """One number; level=True: the query carries a `level` word shown above it."""
    defaults = {"unit": unit, "decimals": decimals}
    if thresholds:
        defaults["thresholds"] = thresholds
        defaults["color"] = {"mode": "thresholds"}
    if mappings:
        defaults["mappings"] = mappings
    defaults["displayName"] = "${__field.labels.level}" if level else title
    p = _base("stat", title, [{"refId": "A", "datasource": DS, "query": query}], [], grid, desc, defaults)
    p["options"] = {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                    "graphMode": "area" if sparkline else "none",
                    "colorMode": "value" if thresholds else "none",
                    "textMode": "value_and_name" if level else "value"}
    return p


def graph(title, series, unit, grid, desc, decimals=0, thresholds=None, props=None, no_value=None):
    """series: list of (display name, measurement, field) or (display name, raw flux).
    props: {series index: [extra field properties]}, e.g. a second axis."""
    targets, overrides = [], []
    for i, s in enumerate(series):
        ref = chr(ord("A") + i)
        query = s[1] if len(s) == 2 else flux(s[1], s[2], empty=True)
        targets.append({"refId": ref, "datasource": DS, "query": query})
        overrides.append({"matcher": {"id": "byFrameRefID", "options": ref},
                          "properties": [{"id": "displayName", "value": s[0]}] + (props or {}).get(i, [])})
    # Bridge nulls only across gaps under 5 min (uploads are every 60 s):
    # a longer gap is the display being off, and the line breaks there.
    custom = {"lineWidth": 2, "fillOpacity": 0, "showPoints": "never", "spanNulls": 300000}
    defaults = {"unit": unit, "decimals": decimals, "custom": custom}
    if thresholds:
        # Faint background bands for the ranges, same colours as the tiles.
        defaults["thresholds"] = thresholds
        custom["thresholdsStyle"] = {"mode": "area"}
        defaults["color"] = {"mode": "palette-classic"}
    if no_value:
        defaults["noValue"] = no_value
    p = _base("timeseries", title, targets, overrides, grid, desc, defaults)
    p["options"] = {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True,
                               "calcs": ["min", "max", "mean"]},
                    "tooltip": {"mode": "multi", "sort": "none"}}
    return p


def row(title, y, collapsed=False, children=(), repeat=None):
    """Section header. A collapsed row holds its panels; an open one is
    followed by them. repeat: a variable; Grafana draws the row and its
    panels once per selected value."""
    _next_id[0] += 1
    r = {"id": _next_id[0], "type": "row", "title": title, "collapsed": collapsed,
         "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": list(children)}
    if repeat:
        r["repeat"] = repeat
    return r


def right_axis(unit, label, **extra):
    return ([{"id": "unit", "value": unit}, {"id": "custom.axisPlacement", "value": "right"},
             {"id": "custom.axisLabel", "value": label}]
            + [{"id": f"custom.{k}", "value": v} for k, v in extra.items()])


# --- what the numbers mean (shown in each panel's (i) tooltip) ---

D_INDOOR_T = ("Room temperature from the BME280 on the device in this room. "
              "Comfortable: 20-24 °C (green). Below 18 blue, above 25 orange, above 28 red.")
D_HUMIDITY = ("Indoor relative humidity. Comfortable: 40-60 % (green). "
              "Below 30 % dry air (orange): dry eyes/throat. "
              "Above 60 % yellow, above 70 % red: mould risk, time to air the room.")
D_PRESSURE = ("Air pressure in hPa, from the desk display (same in every room and outside). "
              "Reads about 4 hPa below weather reports: those are converted to sea level, "
              "Berlin is ~35 m up. Rough guide (weather-report values): under 1000 low, "
              "unsettled, rain and wind likely; 1010-1020 normal; above 1025 high, settled, dry. "
              "The word on the tile uses those, shifted down 4 hPa. "
              "The trend matters more than the value: see Pressure 3h.")
D_PRESSURE_3H = ("Pressure change over the last 3 hours. "
                 "Falling more than 3 hPa (orange/red): weather getting worse, rain or wind coming. "
                 "Rising more than 3 hPa (blue): clearing up. Within ±1: no change.")
D_CO2 = ("CO2 in the room, in ppm, from the SCD41 on the device in this room (one reading per 30 s). "
         "Outdoor air is about 420. Below 800 fresh (green); 800-1000 fine (yellow); "
         "1000-1400 stuffy, concentration drops, time to air the room (orange); "
         "above 1400 open a window now (red). Breathing on the sensor makes it jump.")
D_OUTDOOR = ("Current outdoor temperature and weather in central Berlin (Open-Meteo), "
             "refreshed every 15 min.")
D_AQI = ("European Air Quality Index for Berlin (Open-Meteo, refreshed every 15 min). "
         "0-20 good, 20-40 fair (green), 40-60 moderate (yellow), 60-80 poor (orange), "
         "80-100 very poor (red), above 100 extremely poor (purple).")
D_WIFI = ("WiFi signal strength at the device, in dBm: closer to 0 is stronger. "
          "-30 to -50 excellent, -50 to -67 good (green); -67 to -80 weak, "
          "occasional slow requests (orange); below -80 poor, dropouts (red). "
          "Useful when fetches fail or after moving a device.")
D_STATUS = (f"Online while the device uploads (every 60 s). No upload for {ONLINE_S // 60} min: "
            "shows how long it has been off. Graphs have a gap there, and a marker where it "
            "came back (<device> restarted).")
D_UPTIME = ("Time since the device last restarted. "
            "Drops to zero after a reset: normal after flashing or unplugging, "
            "otherwise a crash or a power problem (check the boot log for BROWNOUT). "
            "Each restart is a marker on the graphs.")
D_POLLEN = ("Pollen in the air, grains per m³ (Open-Meteo, Europe only). "
            "Bands: 1-10 low, 11-50 medium (yellow), above 50 high (red). "
            "Types at zero over the whole time range are left out; "
            "zero outside the season (about Oct-Jan).")
D_WIND_UV = ("Outdoor wind speed (km/h, left axis) and today's maximum UV index (right axis). "
             "UV: 0-2 low, 3-5 moderate, 6-7 high, 8+ very high.")
D_HEAP = ("Memory left on each ESP32. Desk display: ~110-190 KB is normal. "
          "A steady decline over days would mean a memory leak.")

T_INDOOR = steps("blue", (18, "green"), (25, "orange"), (28, "red"))
T_HUMIDITY = steps("orange", (30, "yellow"), (40, "green"), (60, "yellow"), (70, "red"))
T_PRESSURE_3H = steps("red", (-6, "orange"), (-3, "yellow"), (-1, "green"), (1, "text"), (3, "blue"))
T_CO2 = steps("green", (800, "yellow"), (1000, "orange"), (1400, "red"))
T_AQI = steps("green", (40, "yellow"), (60, "orange"), (80, "red"), (100, "purple"))
T_WIFI = steps("red", (-80, "orange"), (-67, "green"))
T_POLLEN = steps("transparent", (11, "yellow"), (51, "red"))
T_STATUS = steps("green", (ONLINE_S, "red"))

W_INDOOR = ([(18, "Cold"), (20, "Cool"), (25, "Comfortable"), (28, "Warm")], "Hot")
W_HUMIDITY = ([(30, "Dry"), (40, "A bit dry"), (60, "Comfortable"), (70, "Humid")], "Too humid")
W_PRESSURE = ([(996, "Low"), (1021, "Normal")], "High")
W_PRESSURE_3H = ([(-6, "Falling fast"), (-3, "Falling"), (-1, "Falling a bit"), (1, "Steady"),
                       (3, "Rising a bit")], "Rising")
W_CO2 = ([(800, "Fresh"), (1000, "Fine"), (1400, "Stuffy")], "Open a window")
W_AQI = ([(20, "Good"), (40, "Fair"), (60, "Moderate"), (80, "Poor"), (100, "Very poor")],
              "Extremely poor")
W_WIFI = ([(-80, "Poor"), (-67, "Weak"), (-50, "Good")], "Excellent")

W = 3  # 8 tiles across the 24-column grid


def tile(i):
    return {"x": i * W, "y": 0, "w": W, "h": 4}


ONLINE_MAP = [{"type": "range", "options": {"from": 0, "to": ONLINE_S,
                                            "result": {"text": "Online", "color": "green"}}}]


def per_device(meas, field):
    """One series per device, named after it."""
    return [(n, flux(meas, field, device=d, empty=True)) for d, n in DEVICES.items()]


CO2_LINES, CO2_PROPS = room_lines("co2", "ppm")
TEMP_LINES, TEMP_PROPS = room_lines("indoor", "temp_c")
HUMIDITY_LINES, HUMIDITY_PROPS = room_lines("indoor", "humidity")
OUTDOOR_COLOR = "#73BF69"

panels = [
    # Whole home: outside, pressure, and which devices are up.
    stat("Outdoor", labelled(outside("outdoor", "temp_c"), WEATHER_LEVEL, 'import "dict"\n'), "celsius",
         tile(0), D_OUTDOOR),
    stat("AQI", labelled(outside("air", "aqi"), W_AQI), "none", tile(1), D_AQI, 0, T_AQI),
    stat("Pressure", labelled(outside("indoor", "pressure_hpa"), W_PRESSURE), "pressurehpa", tile(2),
         D_PRESSURE),
    stat("Pressure 3h", labelled(PRESSURE_3H, W_PRESSURE_3H, PRESSURE_3H_PRELUDE), "pressurehpa", tile(3),
         D_PRESSURE_3H, 1, T_PRESSURE_3H),
] + [
    stat(n, last_seen(d), "dtdurations", tile(4 + i), D_STATUS, 2, T_STATUS, sparkline=False,
         mappings=ONLINE_MAP)
    for i, (d, n) in enumerate(DEVICES.items())
] + [
    stat(f"WiFi {n}", labelled(flux("device", "rssi", device=d), W_WIFI), "dBm", tile(6 + i), D_WIFI, 0,
         T_WIFI)
    for i, (d, n) in enumerate(DEVICES.items())
] + [
    # The rooms picked in the Room menu at the top (all by default), side by
    # side: one value per room on each tile, one line per room on each graph.
    row("Rooms", 4),
    stat("Temperature", room_tile("indoor", "temp_c", W_INDOOR), "celsius",
         {"x": 0, "y": 5, "w": 8, "h": 5}, D_INDOOR_T, 1, T_INDOOR),
    stat("Humidity", room_tile("indoor", "humidity", W_HUMIDITY), "percent",
         {"x": 8, "y": 5, "w": 8, "h": 5}, D_HUMIDITY, 0, T_HUMIDITY),
    stat("CO2", room_tile("co2", "ppm", W_CO2), "ppm", {"x": 16, "y": 5, "w": 8, "h": 5}, D_CO2, 0, T_CO2),
    graph("CO2", CO2_LINES, "ppm", {"x": 0, "y": 10, "w": 24, "h": 8}, D_CO2, 0, T_CO2, props=CO2_PROPS),
    graph("Temperature", TEMP_LINES + [("Outdoor", outside("outdoor", "temp_c", empty=True))],
          "celsius", {"x": 0, "y": 18, "w": 12, "h": 9}, D_INDOOR_T + " " + D_OUTDOOR, 1,
          props={**TEMP_PROPS, len(TEMP_LINES): [{"id": "color", "value": {"mode": "fixed",
                                                                          "fixedColor": OUTDOOR_COLOR}}]}),
    graph("Humidity", HUMIDITY_LINES, "percent", {"x": 12, "y": 18, "w": 12, "h": 9}, D_HUMIDITY, 0,
          T_HUMIDITY, props=HUMIDITY_PROPS),

    row("Outside", 27),
    graph("Pressure", [("Pressure", outside("indoor", "pressure_hpa", empty=True))], "pressurehpa",
          {"x": 0, "y": 28, "w": 24, "h": 8}, D_PRESSURE, 1),
    graph("Air quality (European AQI)", [("AQI", outside("air", "aqi", empty=True))], "none",
          {"x": 0, "y": 36, "w": 12, "h": 9}, D_AQI, 0, T_AQI),
    graph("Pollen (grains/m³)",
          [(n.capitalize(), pollen(n)) for n in ("alder", "birch", "grass", "mugwort", "ragweed")], "none",
          {"x": 12, "y": 36, "w": 12, "h": 9}, D_POLLEN, 0, T_POLLEN, no_value="No pollen in this time range"),
    graph("Outdoor wind and UV", [("Wind", outside("outdoor", "wind_kmh", empty=True)),
                                  ("UV max", outside("outdoor", "uv", empty=True))],
          "velocitykmh", {"x": 0, "y": 45, "w": 24, "h": 8}, D_WIND_UV,
          props={1: right_axis("none", "UV index", lineInterpolation="stepAfter")}),

    # Debugging only: collapsed so it doesn't take space day to day.
    row("Devices", 53, collapsed=True, children=[
        stat(f"Uptime {n}", flux("device", "uptime_s", device=d), "dtdurations",
             {"x": i * 4, "y": 54, "w": 4, "h": 7}, D_UPTIME, 2, level=False)
        for i, (d, n) in enumerate(DEVICES.items())
    ] + [
        graph("WiFi", per_device("device", "rssi"), "dBm", {"x": 8, "y": 54, "w": 8, "h": 7}, D_WIFI),
        graph("Free heap", per_device("device", "heap_free_kb"), "kbytes", {"x": 16, "y": 54, "w": 8, "h": 7},
              D_HEAP),
    ]),
]

ROOM_VAR = {
    "type": "custom", "name": "room", "label": "Room", "multi": True, "includeAll": True,
    "query": ", ".join(f"{n} : {k}" for k, n in ROOMS.items()),
    "current": {"selected": True, "text": ["All"], "value": ["$__all"]},
    "options": [{"selected": True, "text": "All", "value": "$__all"}]
    + [{"selected": False, "text": n, "value": k} for k, n in ROOMS.items()],
}

dashboard = {
    # uid kept from when this was the desk display's alone: old links still work.
    "uid": "desk", "title": "Home", "tags": ["esp32"], "timezone": "Europe/Berlin",
    "schemaVersion": 39, "refresh": "1m", "time": {"from": "now-24h", "to": "now"},
    "editable": False, "panels": panels, "templating": {"list": [ROOM_VAR]},
    # One marker set per room, in the room's colour.
    "annotations": {"list": [{"name": f"Restarts {n}", "datasource": DS, "enable": True,
                              "iconColor": ROOM_COLORS[k],
                              "target": {"refId": "Anno", "query": restarts(k)}}
                             for k, n in ROOMS.items()]},
    "description": "Hover the (i) next to a panel title for what its numbers mean.",
}

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboards", "home.json")
with open(out, "w") as f:
    json.dump(dashboard, f, indent=2, ensure_ascii=False)
    f.write("\n")
print(f"wrote {out}")
