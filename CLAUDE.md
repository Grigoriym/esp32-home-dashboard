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
- Check queries from the dev machine against the live InfluxDB with the
  token in `../esp32-desk-display/main/metrics_secrets.h` (the `.env` in
  the desk repo's old `server/` folder was a rejected leftover).
- Bucket/org stay `desk`, volume names stay `server_*`: renaming either
  loses the data.
