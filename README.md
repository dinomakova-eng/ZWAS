# Wind Resource Assessment System

Wind component of the ZETDC Spatial Data Infrastructure (SDI) system, currently maintained in this standalone workspace. It monitors and analyses eight Zimbabwe wind-assessment points, combining imported Wind Masts observations with live Open-Meteo conditions, ZETDC GIS boundaries, grid infrastructure, reporting, and per-site forecasts.

The active system presents measured wind and environmental source metrics only. Formula-derived generation fields are not calculated or exposed. The former formula implementation is retained, dormant, in `backend/app/wind_energy.py` for possible later reactivation: `P = 0.5 × air density × swept area × wind speed³ × power coefficient × system efficiency`.

## Current capabilities

- Fleet overview with measured mean wind speed, minimum/maximum wind, wind direction, environmental, quality, and availability metrics.
- Interactive ZETDC region, wind-point, and electricity-infrastructure maps.
- Optional Zimbabwe solar-radiance overlay with click-through GHI, DNI, PVOUT, coordinates, and location details; the wind map remains the default view.
- Live 10 m Open-Meteo conditions alongside measured Wind Masts data.
- Historical monthly and daily drill-downs for both mast measurements and the accumulated live-model archive, with CSV/Excel sharing tools.
- Filter-aware reports, advanced analytics, site comparisons, and PDF/CSV exports.
- One-to-180-day forecasts for mean wind speed and air density. The first 16 days use the daily-refreshed Open-Meteo forecast; Wind Masts forecasts correct that signal against overlapping local measurements. A season-aware, rolling-validated regression or statistical baseline extends longer horizons, with source variability and validation error tracked internally.
- Administrator views for source data, wind points, forecast provenance, and users.
- Administrator-managed Gmail and Zimbabwean SMS recipients plus browser subscriptions, dry-run outage simulations, and Gmail/TextBee/Web Push alerts when an asset transitions offline.

## Current data snapshot

`backend/data/wind_points.json.gz` contains 145,817 normalized observations from 1,098 CSV files across eight measured wind points. The combined archive runs from 18 August 2025 to 13 September 2026; each point has its own start and end date, so recent-data windows are calculated per point. Source wind speed is converted from centimetres per second to metres per second during import. The current normalized archive has interval mean/minimum/maximum wind but no interval variability channel. The backend derives wind variability internally for forecast validation, and the importer retains a source variability channel when one is present in a future Windographer export.

The active points are Chivui, Dave, Dickson, Dotito, Mangwe, Mt Darwin, Plumtree, and Vungui. Coordinates come from `backend/data/wind_sites.csv`, and region/district assignments come from the supplied ZETDC boundary data.

Additional sources are kept distinct in the API and interface:

- `backend/data/open_meteo_live_wind.json`: cached hourly Open-Meteo weather for the eight wind-point locations plus a current-month-to-date comparison for Zimbabwe's 10 provinces. Each successful Harare-day refresh requests a rolling 92-day source window and the 16-day provider forecast, merges completed hours into a retained live History archive, excludes future hours from historical screens, and keeps the last successful cache if the provider is unavailable.
- Authenticated API route `/api/gis/grid-infrastructure`: 870 mapped grid features (401 stations, 252 transformers, 133 overhead features, and 84 cable features). The source file lives under `backend/data/gis` and is not publicly served as a static asset.
- IRENA Global Atlas/Vortex: on-demand long-term annual wind resource at 100 m.
- Global Solar Atlas 2.0: the latest Zimbabwe country AAIGRID package currently published by the atlas, downloaded on 28 October 2026. The app ships a local 0.025-degree GHI/DNI/PVOUT grid and a GHI map overlay derived from the official long-term average daily totals. The upstream country package is dated 22 October 2019 and licensed CC BY 4.0.
- OpenStreetMap Nominatim: on-demand reverse-geocoded map location names.

## Run locally

Prerequisites are Python 3 with `venv`, Node.js/npm, and `curl`. From the project root run:

```sh
./start-system.sh
```

The launcher creates `backend/.venv` and installs frontend packages when they are missing, starts both services, waits for their health checks, and stops them together when you press Ctrl+C.

Open:

- Web interface: `http://localhost:5173`
- API: `http://localhost:8000`
- Interactive API documentation: `http://localhost:8000/docs`
- Health check: `http://localhost:8000/health`

There are no built-in credentials. To create the first administrator in a new local installation, run `cd backend && .venv/bin/python bootstrap_admin.py Farai Farai`. The command prompts for the password without placing it in source code or shell history. Bootstrap runs once and never resets an existing account. Outside local testing mode, the first administrator sign-in requires TOTP authenticator enrollment. Thereafter administrators create `admin` or `user` accounts from Administration → Users. User accounts can be enabled or disabled there; disabling immediately revokes their session. Every account can change its own password from the sidebar.

For the current **loopback-only local testing launcher**, administrator TOTP is temporarily bypassed by `WIND_ADMIN_MFA_TEST_MODE=true` (the launcher's default). Set `WIND_ADMIN_MFA_TEST_MODE=false` when starting the launcher to exercise the full MFA flow. The bypass is rejected for non-loopback requests and Vercel, and bypassed sessions stop working when testing mode is disabled. Do not expose a test-mode deployment to users.

This account directory is currently **Wind-only**. It does not yet authenticate against the existing SDI `sdis_session` or administer SDI-wide users and permissions. A disabled-by-default server-side integration provision can mirror verified SDI profiles when a real SDI session validator is supplied; see [backend/SSO_INTEGRATION.md](backend/SSO_INTEGRATION.md). The SDI assessment's SQL-query, photo-caption, and shared-ingress findings require changes to the SDI application and deployment; this repository does not contain those components.

### Run the services separately

Prepare and start the API:

```sh
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cd backend
.venv/bin/uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

In a second terminal, from the project root:

```sh
cd frontend
npm install
npm run dev
```

The Vite development server proxies `/api` to `http://127.0.0.1:8000`, so keep the API on port 8000 unless `frontend/vite.config.ts` is updated too. `FRONTEND_HOST` and `FRONTEND_PORT` may be supplied to `start-system.sh` when only the web listener needs to change.

## Validate changes

Run backend tests:

```sh
cd backend
.venv/bin/python -m pytest -q
```

Run the TypeScript check and production frontend build:

```sh
cd frontend
npm run build
```

## Refresh source data

### Wind archive

Rebuild the normalized runtime dataset from a source directory or archive:

```sh
python3 tools/import_wind_archive.py "/path/to/Wind_Data"
```

The importer accepts the `Wind data` and legacy `Zimbabwe RAW Wind Data` layouts and requires all eight source folders. Optional `--sites` and `--output` arguments override the coordinate CSV and generated dataset paths. The importer validates coordinate aliases before replacing the runtime dataset.

### ZETDC boundaries

Regenerate regional and district GeoJSON from an updated shapefile archive:

```sh
python3 tools/convert_zetdc_boundaries.py "/path/to/ZETDC region & districts boundaries.zip"
```

Regional geometry is written to both the backend and frontend. District geometry remains server-side and is used for wind-point assignments and report filters.

### Grid infrastructure

`tools/build_grid_infrastructure_geojson.py` builds the environment-map layer from ZETDC station, transformer, cable, and overhead SQL exports. Before running it, update the script's `SOURCES` paths to the local export locations, then run:

```sh
python3 tools/build_grid_infrastructure_geojson.py
```

### Solar resource map

Refresh the local solar grid after downloading the current Zimbabwe **AAIGRID · LTAym AvgDailyTotals** package from the [Global Solar Atlas download page](https://globalsolaratlas.info/download/zimbabwe):

```sh
python3 tools/build_solar_resource.py "/path/to/Zimbabwe_GISdata_LTAym_AvgDailyTotals_GlobalSolarAtlas-v2_AAIGRID.zip"
```

The builder averages the official GHI, DNI, and PVOUT rasters to a common 0.025-degree application grid, then writes `backend/data/solar_resource_grid.json.gz` and the georeferenced `frontend/public/gis/zimbabwe-solar-ghi.png` overlay.

## Configuration and operating notes

- `AUTH_DB_PATH` selects the local SQLite account database. It defaults to the ignored, owner-readable `backend/data/users.sqlite3`; back up this file and its adjacent `users.key` together. Docker Compose keeps the account database on a named volume.
- For serverless production, set `DATABASE_URL` to a durable PostgreSQL database using a dedicated, non-superuser application role and a CA-verified TLS connection (`sslmode=verify-full`). The role needs `CREATE` on its application schema for the account and live-snapshot tables; it does not need superuser privileges or access to customer tables. Set `AUTH_ENCRYPTION_KEY` to a stable Fernet key stored in the hosting platform's secret manager. Generate it with `python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` and copy it to the secret manager. Changing or losing this key prevents existing administrators' TOTP verification. Run `bootstrap_admin.py` once against that database before opening access.
- Serve the web interface and API on the same HTTPS origin. The API redirects non-loopback HTTP to HTTPS and sets HSTS and `Secure`, `HttpOnly`, `SameSite=Strict` session cookies on HTTPS. Local development is limited to loopback HTTP. Terminate TLS at a trusted reverse proxy or HTTPS host and preserve the original host and scheme headers. For a self-managed trusted reverse proxy, set `TRUST_PROXY_HEADERS=true` only when the API is unreachable except through that proxy and the proxy overwrites forwarded headers; Vercel's platform proxy is detected automatically.
- Administrator MFA is mandatory except for the explicit `WIND_ADMIN_MFA_TEST_MODE=true` loopback-only local test mode. Leave that variable unset in production. A local test-mode admin session cannot be reused once the bypass is turned off.
- `GMAIL_SMTP_USER` and `GMAIL_SMTP_APP_PASSWORD` enable email delivery through Gmail SMTP. Use a Google app password rather than the account password.
- `ALERT_LIVE_SEND_ENABLED=true` is the explicit safety switch for real test delivery; it defaults to disabled.
- `VAPID_PRIVATE_KEY`, `VAPID_PUBLIC_KEY`, and `VAPID_SUBJECT` authenticate free browser Web Push delivery. Generate them with the setup helper rather than copying secrets into shell history.
- `TEXTBEE_API_KEY` enables TextBee SMS delivery through a paired Android phone. `TEXTBEE_BASE_URL` defaults to `https://api.textbee.dev/api/v1`; `TEXTBEE_DEVICE_ID` and `TEXTBEE_SIM_SUBSCRIPTION_ID` optionally select a phone and SIM.
- `ALERT_STORE_PATH` optionally changes the durable JSON recipient/audit store from `backend/data/alert_settings.json`. Provider secrets are never stored in that file.
- `NOMINATIM_URL`, `NOMINATIM_USER_AGENT`, and `NOMINATIM_EMAIL` configure OpenStreetMap reverse geocoding.
- The dormant wind formula and its last settings are preserved in `backend/app/wind_energy.py` and `backend/data/wind_energy_settings.json`; neither is connected to active API responses or interface views.
- Open-Meteo, IRENA, and Nominatim features require outbound internet access; imported mast data and the cached wind, grid, and solar layers remain local.
- Opening an administrator session requests a global Open-Meteo refresh. The Live wind speed summary drill-down also provides administrators with a confirmed **Refresh live data** action. Regular users read the authenticated snapshot. Serverless deployments keep the shared snapshot and a refresh lease in PostgreSQL, so cold instances do not independently fetch the provider on every request. Provider requests use certificate-verified HTTPS, reject redirects, and cap response size; maps, summaries, analytics, reports, predictions, and History use the same snapshot.
- User accounts, password history, MFA secrets, login throttling, sessions, and identity audit events persist in the account database. Saved reports remain in backend process memory and reset on restart.
- Email/SMS recipients, browser push subscriptions, asset transition states, and the latest 500 delivery audit entries are retained in the alert store across backend restarts.
- `docker-compose.yml` runs the services with a persistent SQLite account volume. The optional TimescaleDB scaffold is behind the `database` profile and requires `POSTGRES_PASSWORD` in `.env`; the application does not use its superuser account. In serverless production, the dedicated PostgreSQL application role described above stores accounts and the shared live snapshot.

## Outage email, TextBee SMS, and Web Push alerts

The Administration → Outage alerts workspace can onboard Gmail addresses and Zimbabwean mobile numbers, and subscribe, pause, activate, or remove browsers. Each user selects **Enable on this browser** and grants notification permission once. **Preview alert** produces the exact email/SMS/Web Push preview without contacting a provider. **Send test alert** sends real messages through each configured channel after explicit confirmation and records every result.

For local live delivery, configure provider credentials through hidden terminal
prompts. The helper writes them atomically to the git-ignored `.env` file with
owner-only (`0600`) permissions, so secrets do not enter shell history:

```sh
python3 tools/configure_alert_providers.py setup-push --subject mailto:alerts@example.com
python3 tools/configure_alert_providers.py configure-gmail   # optional
python3 tools/configure_alert_providers.py configure-textbee
python3 tools/configure_alert_providers.py verify
./start-system.sh
```

The setup command generates a local P-256 VAPID key pair, enables live delivery,
and stores the private key only in the owner-readable `.env` file. The verify
command checks that the key pair matches and, when Gmail is configured,
authenticates to Gmail without sending mail. `python3
tools/configure_alert_providers.py status` reports readiness without displaying
credentials. Gmail requires a Google app password for the sender account.
Web Push itself has no SMS, mobile-carrier, or per-message gateway charge.

TextBee requires a verified account, an Android 7+ phone, its APK, and a SIM
that can send SMS. Pair the phone from the TextBee dashboard, grant the Android
SMS permission, keep the phone online with unrestricted battery use, create a
dedicated API key, then run `configure-textbee`. The hosted free plan has usage
limits, and the mobile carrier's normal SMS allowance or charges still apply.

Notification delivery opens only outbound, certificate-validated connections: implicit TLS to `smtp.gmail.com:465`, HTTPS to TextBee, and HTTPS to the browser vendor's push service. The TextBee API key stays server-side and is sent only in the `x-api-key` header. Web Push payloads are encrypted for the subscribed browser and requests are authenticated with VAPID. No SMS or push webhook/inbound listener is created. Subscription endpoints and encryption keys are never returned by the admin list API. Local development and Docker-published ports bind to `127.0.0.1` by default, so they are not exposed on the LAN. Browser subscription works on `localhost`; a production installation must use HTTPS at an authenticated reverse proxy while keeping the backend private.

An authenticated administrator or telemetry integration records a status transition through `PATCH /api/admin/wind-assets/{id}/status` (the Vite proxy adds `/api` locally). A transition from operational/maintenance to `offline` dispatches one alert per enabled recipient channel; repeated offline updates do not duplicate alerts. The request includes the downtime reason and optional ISO timestamp:

```json
{
  "status": "offline",
  "reason": "Logger communications link unavailable",
  "occurred_at": "2026-10-27T14:30:00+02:00"
}
```

Moving the asset back to `operational` rearms the next offline transition. Delivery failures are isolated per channel and appear in the admin audit.

## Project structure

- `frontend/`: React, TypeScript, Vite, Leaflet, and Recharts interface.
- `backend/app/`: FastAPI routes, authentication boundary, data services, metrics, environmental integrations, and forecasting.
- `backend/data/`: normalized mast data, live-weather cache, coordinates, and server-side GIS layers.
- `backend/tests/`: data, GIS, metric, history, environment, and forecasting tests.
- `backend/migrations/`: proposed PostgreSQL/TimescaleDB schema for a persistent deployment.
- `tools/`: wind-data, GIS, grid, and spreadsheet generation utilities.
- `system-screenshots/`: captured interface pages and packaged screenshots.
