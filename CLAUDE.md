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
- A query filtered to one device must regroup (`group(columns:
  ["_measurement", "_field"])` + sort, as `flux(device=)` does): the
  desk display's points from before the `room` tag and after are separate
  series, so it draws two lines / two tile values otherwise.
- Grafana doesn't fill dashboard variables (`${room:json}`) into
  annotation queries: the Flux fails and the markers just vanish, no
  error shown. Panel queries are fine.
- Checking queries against InfluxDB doesn't prove the page works (that
  missed the vanished markers). Look at the rendered page: headless
  Chromium `--screenshot` of `http://localhost:34897/d/desk/home?kiosk`
  (no login needed); which Chromium binary on this machine:
  `docs/machine.local.md`. `POST /api/ds/query` also works anonymously,
  to see what Grafana itself returns for a query.
