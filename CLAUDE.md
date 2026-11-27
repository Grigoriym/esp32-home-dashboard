# ESP32 home dashboard

InfluxDB 2 + Grafana (Docker Compose) for the home ESP32 devices:
`../esp32-desk-display` (device=desk) and `../esp32-flipclock` (device=clock).
Moved out of the desk display's `server/` on 2026-11-27, history kept.
What it is and the data layout: `README.md`; setting up / moving an
install: `INSTALL.md`.

- Runs on the always-on home box, Grafana `http://192.168.0.139:34897/`,
  InfluxDB `:34898`. This machine IS the home box: the stack runs from
  this repo folder (`docker compose up -d` here), no SSH needed.
- The dashboard is generated: edit `grafana/make_dashboard.py`, run it,
  commit both it and `grafana/dashboards/home.json`.
- Tags: `device` (fixed per firmware) and `room` (`METRICS_ROOM` per
  install). Points without `room` are the desk display's from before
  2026-11-27, counted as `office` (`ROOM_OF`).
- Check queries against the live InfluxDB with `INFLUX_TOKEN` from this
  repo's `.env` (gitignored; same token as the firmware's
  `metrics_secrets.h`, checked 2026-11-27).
- Bucket/org stay `desk`, volume names stay `server_*`: renaming either
  loses the data. `docker compose up` warns the volumes were "created for
  project server": harmless, don't "fix" it, and never `down -v`.
