# Home dashboard

InfluxDB (stores the readings) + Grafana (the dashboard page), in Docker
Compose, for the ESP32 devices at home:
[esp32-desk-display](https://github.com/Grigoriym/esp32-desk-display) and
the flip clock. Each POSTs its readings every minute (its `main/metrics.c`);
Grafana shows them per room, as graphs over any time range. Moved here
from the desk display's `server/` folder on 2026-11-27 (history kept).

Run it on an **always-on machine on the devices' WiFi/LAN**: the ESP32s
talk plain HTTP to it and can't reach Tailscale.

## Setup

Full step-by-step (prerequisites, verification, firewall, what to hand
back) for setting it up on another machine: **`INSTALL.md`**. Short
version:

1. Clone this repo on the machine, then in it:

   ```sh
   cp .env.example .env
   # INFLUX_TOKEN: openssl rand -hex 32; INFLUX_ADMIN_PASSWORD: anything
   docker compose up -d
   ```

2. Firmware, per device: `cp main/metrics_secrets.h.example main/metrics_secrets.h`,
   set `METRICS_HOST` to the machine's LAN IP, `METRICS_TOKEN` to the
   same `INFLUX_TOKEN` and `METRICS_ROOM` to its room, build and flash. The boot log says
   `metrics: uploading to <ip>`, then `metrics: upload OK` about a minute
   later (or `upload failed, saving readings to flash ...`, logged once until it recovers).

3. Open `http://<machine>:34897`: the "Home" dashboard is the home
   page, no login needed (read-only). Log in as `admin` /
   `INFLUX_ADMIN_PASSWORD` to change things; the provisioned dashboard
   itself is read-only: edit `grafana/make_dashboard.py` and run it
   (`python3 grafana/make_dashboard.py` regenerates
   `grafana/dashboards/home.json`; Grafana reloads it). Every panel has an
   (i) tooltip saying what its numbers mean; keep that when adding one.

Give the machine a fixed LAN IP (DHCP reservation in the router), or the
devices lose it after a router restart.

The dashboard: whole-home tiles at the top (outdoor, AQI, pressure, which
devices are online, their WiFi), then Rooms: the rooms picked in the Room
menu at the top side by side (one value per room on each tile, one line per
room on each graph, outdoor temperature once), then Outside, then Devices (collapsed:
uptime, WiFi, free heap per device). Restarts are markers on every graph,
in the colour of the device's room (same as its lines on the room graphs).

## Data

Bucket `desk`, org `desk` (names from when this was the desk display's
alone; renaming would lose the data), kept forever (a few KB a day per
device). Every point has two tags:

| Tag | Values |
|---|---|
| `device` | which board sent it, fixed in its firmware: `desk` (desk display), `clock` (flip clock) |
| `room` | where it stands, `METRICS_ROOM` in its `metrics_secrets.h`: `bedroom`, `office`. Points from before 2026-11-27 have none: the dashboard counts them as `office` |

A new device or room: add it to `DEVICES` / `ROOMS` in
`grafana/make_dashboard.py` and run it.

Measurements, all fields floats:

| Measurement | Fields |
|---|---|
| `indoor` | `temp_c`, `humidity`, `pressure_hpa` (BME280, 10 s old at most) |
| `co2` | `ppm` (SCD41) |
| `outdoor` | `temp_c`, `wind_kmh`, `uv`, `weather_code` (Open-Meteo, refreshed every 15 min; desk display only) |
| `air` | `aqi`, `alder`, `birch`, `grass`, `mugwort`, `ragweed` (same cadence; desk display only) |
| `device` | `uptime_s`, `heap_free_kb`, `rssi` |

A measurement only appears once the device has data for it. Each line
carries the device's own time (readings saved on its flash while the
server was down arrive later with their original time).

InfluxDB's own UI (`http://<machine>:34898`, `admin` / password) has a data
explorer for ad-hoc queries.

## Feed (`feed/`)

A small service next to InfluxDB and Grafana: it fetches the outside APIs
over HTTPS and serves the devices exactly what they draw over plain HTTP,
so the ESP32s need no TLS (each HTTPS call cost them ~30-40 KB of heap).
Python, standard library only; tests: `python3 -m unittest discover -s feed`.

- `GET http://<this machine>:34896/clock` -> weather, air and warnings in
  one small JSON, ready to draw (format: the top of `feed/feed.py`):
  `{"weather":{"temp_c":2,"icon":"snow","rain":"SNOW TILL 15:00",...},"air":{"aqi":22,"aqi_label":"FAIR","pollen":"",...},"alerts":{"count":0,...}}`.
  Weather: Open-Meteo's forecast for the times, the nearest DWD station
  (Bright Sky) for whether what falls now is snow. Each block is refreshed
  every 10 min in the background and is `null` after an hour without good data.
- `GET /health` -> `ok`.
- Location: `FEED_LAT` / `FEED_LON` in `docker-compose.yml`.
