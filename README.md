# Smart Medicine Storage, Quality Monitoring & Expiry Alerting System Using ML

**Local-first and privacy-focused:** all data, models, images and logs stay on your own
machine/server. No cloud account, no telemetry phone-home, no third-party data sharing.
Runs fully offline with `docker compose up --build`.

Industry-configurable, offline-first PWA + REST API system for critical storage
operations (Pharma, Bio, Space, Nuclear, Oil, Marine, Motorsports).
Built as ONE repository: `core/` (Django 5 + DRF + LangGraph) and `services/`
(FastAPI wrappers around the 9 source repos). See `INTEGRATION_MAP.md` for the
per-repo purpose, reused code, datasets, weights, conflicts and credits.

## What is included

- Auth + RBAC: **Admin**, **Store Manager**, **Viewer** (token auth, session login UI).
  Server-side 403 for Viewer writes, login lockout, expiring tokens, change-password,
  admin user create/deactivate/role change, audit log with user/IP/time.
- Observability: **OpenObserve** (logs/traces/metrics) via OpenTelemetry OTLP HTTP.
  The app stays usable when OpenObserve is down.
- Generic models: `IndustryConfig`, `Asset`, `Consignment`, `Batch`, `StorageUnit`,
  `SensorReading`, `QualityCheck`, `RiskAssessment`, `Alert`, `AuditLog`,
  `DatasetVersion`, `ModelVersion`, `UserProfile`.
- Consignment receive → batch split → storage allocation. Seeded example:
  **Dolo 650 Batch 1620**.
- Quality subsystem: CV defect detection (pill/strip/blister) + temperature anomaly
  + quality review, wrapping `computer-vision-quality-control`,
  `Major-Project-B-Tech`, `ml_temperature_anomaly`.
- Expiry subsystem: OCR/CV expiry extraction + automated expiry flow, wrapping
  `expiration-date-detection`, `OCR_Expiration_Date` (including its dot-matrix
  `.traineddata` models), `Automated-expiry-date-detection-system`.
- Storage subsystem: `pharmacentral_project` model/RBAC patterns,
  `AI-Pharmacy-Management-System` FEFO/expiry/audit rules,
  `inventory_optimization_replenishment` EOQ/safety-stock/reorder optimizer
  (imported directly by the inventory service).
- Risk engine: `Normal`, `Expiring Soon`, `Critical`, `Expired`,
  `Quality Review Required`.
- Real-time dashboard (5s auto-refresh, PWA offline cache) + centralized logging
  (`core/var/logs/core.log`, `email.log`, `services` logs).
- Alert automation with **LangGraph**: 30-day, 7-day, expired, quality,
  temperature, acknowledge, escalation, email + dashboard.
- Admin retraining loop: upload dataset → DatasetVersion → train → ModelVersion →
  run algorithm (evaluate) → activate (services pick up the active artifact).
- Reports PDF/CSV (expiry + inventory/replenishment), replenishment decisions.
- Fixed CV/OCR API JSON:
  `{status, confidence, evidence_image, extracted_text, expiry_date, risk, source_repo}`.
- Docker Compose for local server, `.env.example`, hosting steps below.

## Clone and run (clean clone)

```bash
git clone https://github.com/Ashwinkumar006/smart-medicine-system.git
cd smart-medicine-system
cp .env.example .env
# Edit .env: set DJANGO_SECRET_KEY, O2_ROOT_USER_PASSWORD, and any alert channels.
docker compose up --build
```

Open http://localhost:8000. Logins: `admin/admin123` (Admin), `manager/manager123` (Store Manager), `viewer/viewer123` (Viewer).

Ports: core/PWA 8000; quality 8101; expiry 8102; temperature 8103; inventory 8104; OpenObserve 5080.

### .env setup for alert channels

- Email/Outlook: set `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`, `ALERT_EMAIL_TO`.
- Slack: set `SLACK_WEBHOOK_URL` and optional `SLACK_CHANNEL`.
- Discord: set `DISCORD_WEBHOOK_URL` and optional `DISCORD_CHANNEL`.
- Linear: set `LINEAR_API_KEY`, `LINEAR_TEAM_ID`, `LINEAR_PROJECT_ID` for critical-alert issues.
- Leave a channel blank to disable it. Alerts still create dashboard alerts and write logs.

## Run locally (without Docker)

Prerequisite: Python 3.12, `tesseract-ocr` binary (for expiry OCR; e.g.
`sudo apt install tesseract-ocr`). SQLite is the default DB.

```bash
cp .env.example .env                # optional for local defaults

python3 -m venv .venv               # or use a venv on a normal filesystem
source .venv/bin/activate
pip install -r requirements-core.txt \
            -r services/requirements/quality.txt \
            -r services/requirements/expiry.txt \
            -r services/requirements/temperature.txt \
            -r services/requirements/inventory.txt

# 1) Start the 4 subsystem FastAPI services (separate terminals or one command)
(cd services && uvicorn quality_api:app --host 127.0.0.1 --port 8101) &
(cd services && uvicorn expiry_api:app --host 127.0.0.1 --port 8102) &
(cd services && uvicorn temperature_api:app --host 127.0.0.1 --port 8103) &
(cd services && uvicorn inventory_api:app --host 127.0.0.1 --port 8104) &

# 2) Start Django core
cd core
python manage.py migrate
python manage.py seed_data
python manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000 — demo logins:
`admin/admin123` (Admin), `manager/manager123` (Store Manager),
`viewer/viewer123` (Viewer).

Each service also has its own requirements file under `services/requirements/`
to avoid dependency conflicts from the source repos (e.g. quality vs expiry vs
inventory pins). Docker installs the compatible union.

## Run with Docker Compose (local server)

```bash
cp .env.example .env
docker compose up --build
```

Or use the one-command installers: `./install.sh` (Linux/macOS) or `install.bat` (Windows).

- Core/PWA: http://localhost:8000
- Quality CV API: http://localhost:8101/docs
- Expiry OCR API: http://localhost:8102/docs
- Temperature API: http://localhost:8103/docs
- Inventory API: http://localhost:8104/docs

The compose stack shares `core/var` (evidence images, model artifacts, dataset
uploads, logs) between core and services via a named volume.

## Full-flow test (run after services + core are up)

```bash
bash scripts/e2e_test.sh
```

Tests: login → consignment → batch → image upload → OCR expiry → CV quality →
temperature check → risk → alert → acknowledge → report (PDF/CSV), plus the
retraining loop (dataset upload → train → evaluate → activate) and RBAC checks.
Result is written to `scripts/e2e_result.txt`.

## Production auth and security settings

All settings come from `.env` (copy `.env.example`; never commit `.env`, it is in `.gitignore`).

- `DJANGO_DEBUG=0` is the default. Set `DJANGO_ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`
  to your real host names. Put `DJANGO_SECRET_KEY` only in `.env`.
- `DJANGO_SECURE_COOKIES=1` sets `SESSION_COOKIE_SECURE` and `CSRF_COOKIE_SECURE`
  (the default when `DEBUG=False`). Serve behind HTTPS in production and set
  `DJANGO_BEHIND_PROXY=1` plus `DJANGO_SECURE_SSL_REDIRECT=1` when a proxy terminates TLS.
  `DJANGO_SECURE_HSTS_SECONDS=31536000` enables HSTS.
- `SESSION_COOKIE_AGE=28800` (8h), `TOKEN_TTL_HOURS=8`: tokens expire server-side.
  Logout deletes the token; a reused token returns 401.
- Password hashing uses Django's default PBKDF2. Strong validators are enabled:
  similarity, minimum length 8, common password, numeric only.
- Login lockout: 5 failed attempts from the same username+IP lock login for 15 minutes
  (`LOGIN_LOCKOUT_MAX_ATTEMPTS`, `LOGIN_LOCKOUT_MINUTES`). Locked login returns 429.
- Roles (server-side on every endpoint; the UI also hides write actions):
  - **Admin**: full access, users, roles, industry switch, retraining.
  - **Store Manager**: consignments, storage, quality/expiry uploads, temperature
    readings/hardware, alerts, reports.
  - **Viewer**: read-only. Write endpoints return 403 even if the UI is bypassed.
- API endpoints: `/api/auth/login/` and `/api/health/` (`/healthz/`) are the only
  anonymous API endpoints. All other `/api/` endpoints return 401 without a valid token.
- Auth endpoints: `POST /api/auth/change-password/`, `GET|POST /api/users/`,
  `POST /api/users/{id}/deactivate/`, `POST /api/users/{id}/activate/`,
  `POST /api/users/{id}/role/` (all admin-only except change-password).
- Audit log records login success/fail/lockout, logout, password change, user
  create/activate/deactivate, role change, with actor, IP address and timestamp
  (visible at `/api/audit-logs/` and the Audit Log tab).

## Observability with OpenObserve

OpenObserve runs in `docker-compose.yml` on **http://localhost:5080** with the
persistent volume `openobserve_data`. Credentials come from `.env`:
`O2_ROOT_USER_EMAIL` / `O2_ROOT_USER_PASSWORD` (mapped to OpenObserve's
`ZO_ROOT_USER_EMAIL` / `ZO_ROOT_USER_PASSWORD`).

1. `cp .env.example .env` and set strong values for `O2_ROOT_USER_EMAIL` and
   `O2_ROOT_USER_PASSWORD`.
2. `docker compose up --build -d`. Core and the 4 FastAPI services send
   logs, traces and metrics to `http://openobserve:5080/api/default` using OTLP HTTP.
3. Log in at http://localhost:5080 with the same `O2_ROOT_USER_EMAIL` /
   `O2_ROOT_USER_PASSWORD`.

### Service names, logs, traces, metrics

- Traces/logs/metrics carry `service.name` = `smartmed-core`, `smartmed-quality`,
  `smartmed-expiry`, `smartmed-temperature`, `smartmed-inventory`, and
  `deployment.environment=production`.
- Structured JSON logs include `trace_id`, `span_id`, request latency and status
  code; CV/OCR events include `cv_latency_ms` / `ocr_cv_latency_ms`, `confidence`,
  `defect_detected`/`expiry_confirmed`, `batch_id`, `sector`; alert events include
  `alert_created` with `alert_type`/`sector`; hardware events include
  `hardware_reading`/`hardware_breach`; offline sync emits `offline_sync_flush`.
- Metrics: `smartmed_requests_total`, `smartmed_request_duration_ms`,
  `smartmed_cv_frames_analyzed_total`, `smartmed_cv_defect_frames_total`,
  `smartmed_expiry_confirmed_total`, `smartmed_alerts_created_total`,
  `smartmed_hardware_readings_total`, `smartmed_hardware_breaches_total`,
  `smartmed_queue_depth` (offline queue depth).

### Dashboards and alert rules

Provision the dashboards **System Health**, **CV Quality**, **Expiry Alerts** and
**Hardware Telemetry** plus the 5 alert rules with one idempotent script:

```bash
python3 scripts/provision_openobserve.py
```

The script uses OpenObserve's API (`/api/default/dashboards`,
`/api/v2/default/alerts`, `/api/default/alerts/destinations`) with the credentials
from `.env`. It creates a placeholder HTTP destination `smartmed_alerts_webhook`
(`O2_ALERT_WEBHOOK_URL`, default `https://example.com/webhook`); change that to
your real webhook or replace it with an email destination in OpenObserve.

Manual steps instead of the script: OpenObserve UI → **Dashboards** → **Import**
to import a dashboard JSON, or re-run the script. For alert rules, UI → **Alerts**
→ **Add Alert**, paste the SQL from `scripts/provision_openobserve.py`.

Documented alert rules:

| Rule | Condition (window) | SQL |
|---|---|---|
| Core down | no `smartmed-core` events (`< 1`, 5m) | `SELECT count(*) FROM "default" WHERE service_name='smartmed-core'` |
| Service 5xx spike | `>= 10` 5xx responses (5m) | `SELECT count(*) FROM "default" WHERE status_code >= 500` |
| CV defect rate high | `>= 20%` defective frames (15m) | defect count / total count where `event='cv_quality'` |
| Expired batch | `>= 1` expired alert (15m) | `WHERE event='alert_created' AND alert_type='expired'` |
| Sensor failure 60s | no hardware readings in 60s (`< 1`, 1m) | `WHERE event='hardware_reading'` |

### OTLP environment variables

| Variable | Default | Purpose |
|---|---|---|
| `OBSERVABILITY_ENABLED` | `1` | Set `0` to disable OTLP export |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://openobserve:5080/api/default` | OTLP HTTP base URL (`/v1/traces`, `/v1/logs`, `/v1/metrics` appended) |
| `OTEL_EXPORTER_OTLP_TIMEOUT_MS` | `2000` | Short exporter timeout (seconds = ms/1000) |
| `O2_ROOT_USER_EMAIL` / `O2_ROOT_USER_PASSWORD` | from `.env` | Basic auth header for OTLP calls (never logged) |
| `APP_ENV` | `production` | `deployment.environment` resource attribute |

Exporters run asynchronously in background batch processors with a 2 second
timeout. If OpenObserve is down, requests, uploads, camera/CV work and alerts keep
running; logs remain in the local JSON log files and stdout.

### Retention and backup

- Retention: set `O2_RETENTION_DAYS` (default `30`). It maps to OpenObserve's
  `ZO_COMPACT_DATA_RETENTION_DAYS` and controls how long streams keep data.
- Data volume: `openobserve_data` (mounted at `/data`). Back it up with a tar of the
  volume, for example:
  `docker run --rm -v smart-medicine-repos_openobserve_data:/data -v "$PWD":/backup alpine tar czf /backup/openobserve_backup.tgz -C /data .`
- Restore: extract the backup into the same volume while the container is stopped.
- Local core logs also stay in `core/var/logs/core.log` (mounted via `smartmed_shared`).

### Verification scripts

- Full app flow: `bash scripts/e2e_test.sh` (writes `scripts/e2e_result.txt`).
- Auth hardening + OpenObserve checks: `bash scripts/verify_production.sh`
  (writes `scripts/verify_result.txt`).

## Free hosting steps

The system is containerised and works with free tiers. Set `DATABASE_URL` for
Postgres; set the 4 `SERVICE_*_URL` env vars to the deployed service URL.

### 1. Neon (free Postgres)
1. Create a project at https://neon.tech, copy the connection string.
2. Set `DATABASE_URL=postgresql://USER:PASSWORD@HOST/DB?sslmode=require` on the
   core service. Migrations run on container start (`python manage.py migrate`).

### 2. Supabase (free Postgres + optional file storage)
1. Create a project at https://supabase.com → Project Settings → Database → copy
   the connection string (use the pooler URI, port 6543).
2. Set `DATABASE_URL` on core. Optionally use Supabase Storage for evidence
   images (mount/point `EVIDENCE_DIR` or sync `core/var/evidence`).

### 3. Hugging Face Spaces (free Docker host for the FastAPI services)
1. Create a Docker Space at https://huggingface.co/new-space.
2. Push this repo (or the `services/`, `computer-vision-quality-control/`,
   `expiration-date-detection/`, `OCR_Expiration_Date/OCR_Ensemble` +
   `Image_Processing/`, `inventory_optimization_replenishment/` folders and
   `docker/services.Dockerfile` as the Space Dockerfile).
3. Expose port 8101 (or run each service as its own Space) and use the Space URL
   as `SERVICE_*_URL` on Render.

### 4. Render (free web service for Django core)
1. New → Web Service → connect the repo.
2. Runtime: Docker; Dockerfile path: `docker/core.Dockerfile`; add env vars from
   `.env.example` (set `DATABASE_URL` from Neon or Supabase, `DJANGO_DEBUG=0`,
   `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS=<service>.onrender.com`,
   `CSRF_TRUSTED_ORIGINS=https://<service>.onrender.com`,
   `SERVICE_*_URL` to your Hugging Face Space URLs).
3. Render sets `$PORT`; start command used by the Dockerfile listens on 8000 —
   for Render change the bind to `0.0.0.0:$PORT`:
   `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --timeout 120`.

## Key API endpoints

| Method | Path | Description |
|---|---|---|
| POST | `/api/auth/login/` | Login → token + role + industry labels/rules |
| POST | `/api/consignments/receive/` | Consignment receive + batches |
| POST | `/api/consignments/{id}/split/` | Batch split |
| POST | `/api/batches/{id}/allocate/` | Storage allocation |
| POST | `/api/batches/{id}/expiry-scan/` | Expiry OCR/CV upload |
| POST | `/api/batches/{id}/quality-check/` | CV quality upload |
| POST | `/api/sensors/reading/` | Temperature reading + anomaly |
| GET/POST | `/api/batches/{id}/risk/` | Compute batch risk |
| POST | `/api/alerts/run/` | LangGraph scan + email/dashboard + escalation |
| POST | `/api/alerts/{id}/acknowledge/` | Acknowledge via LangGraph |
| GET | `/api/dashboard/`, `/api/replenishment/` | Real-time dashboard, replenishment |
| GET | `/api/reports/expiry/?output=pdf\|csv` | Expiry report |
| GET | `/api/reports/inventory/?output=pdf\|csv` | Inventory report |
| POST | `/api/retrain/datasets/` | Upload dataset (admin) |
| POST | `/api/retrain/datasets/{id}/train/` | Train model (admin) |
| POST | `/api/models/{id}/run/` | Evaluate model (admin) |
| POST | `/api/models/{id}/activate/` | Activate model (admin) |
| POST | `/api/industries/{id}/activate/` | Switch industry labels/rules (admin) |

## Retraining dataset formats

- **quality**: `.zip` containing `good/` and `defect/` image folders, or images
  plus `labels.csv` with columns `filename,label` (`good`/`defect` or 0/1).
- **temperature**: `.csv` with `timestamp,value` columns (Fahrenheit auto-detected).

## Credits

All reusable code, models, datasets and rules belong to the original 9 source
repos listed with links/purposes in `INTEGRATION_MAP.md`.

## Dataset verification results (Dec 20, 2026)

| Source repo / dataset | Count | Run result |
|---|---|---|
| Pill-Defects (real labeled images) | 355 images (215 defect / 140 normal) | Quality model v3 trained+activated: accuracy 1.0, precision 1.0, recall 1.0, F1 1.0 (test 89). |
| NAB ambient_temperature_system_failure (real) | 7267 rows | Temperature model v1 trained+activated: samples 7267, anomaly_rate 0.005, range 14.14-30.12 C. |
| expiration-date-detection | 5 jpg/jpeg | Expiry scan: 2 ok, 3 review/no-date. HTTP 200. |
| OCR_Expiration_Date | 75 png | Expiry scan: 25 ok / 50 review; 50 no-date. Avg conf 0.639. |
| computer-vision-quality-control | MVTec AD | BLOCKED: no dataset/weights in repo. Quality smoke on dilsad.jpeg → defect 0.942. |
| ml_temperature_anomaly | temperature_failure.csv | BLOCKED originally; now real NAB CSV used. |
| Major-Project-B-Tech | Roboflow links | BLOCKED: external download requires API key. |

Real camera (hardware): `/dev/video0` captured 1280x720 JPEG. Quality service → defect, confidence 0.8667. Expiry service → review, expiry_date null, confidence 0.4086. Manual strip test pending user.

## Real camera manual test

See `REAL_CAMERA_TEST.md` (status: manual test pending by user). Generated/fake feeds are
labelled fake and are not real-camera verification.

## Device usage

Devices connect through the core API and the browser. The UI and API accept:

- Built-in camera: use the browser camera on the Quality/Expiry upload screens. The
  browser captures a frame and posts it to `/api/batches/{id}/quality-check/` or
  `/api/batches/{id}/expiry-scan/`.
- External USB camera: plug in the camera, then select it in the browser camera
  picker (or use `ffmpeg -f v4l2 -i /dev/videoN` on Linux to capture a JPEG and
  upload it). USB here means camera/scanner/probe devices.
- CCTV via RTSP/IP stream URL: enter the RTSP or HTTP stream URL in the device
  settings. The server pulls frames from the stream URL and runs quality/expiry
  checks. CCTV means RTSP/IP stream, not a local webcam.
- Bluetooth sensors: connect the sensor over Bluetooth to the host, then post
  readings to `/api/sensors/reading/` (temperature, humidity, pressure, etc.).
  Bluetooth here means sensors only.
- USB devices: connect a USB camera, scanner, or probe, then upload captured
  images or readings through the same endpoints.

Sensor usage steps:

1. Start core and services (`docker compose up --build`).
2. Open http://localhost:8000 and log in as Store Manager or Admin.
3. Go to the batch detail page and use Quality check or Expiry scan to upload an
   image, or use the Sensors tab to submit a reading.
4. For automated streams, set the device URL/token in the device settings and the
   server polls the stream on the configured interval.
5. View results in the dashboard and alerts.

## Open-source repos and weights used per subsystem

| Subsystem | Source repo | Reused code / weights |
|---|---|---|
| Quality CV | computer-vision-quality-control | Defect detection models, histogram+edge+grid features |
| Quality CV | Major-Project-B-Tech | Roboflow pill-defect dataset links (external) |
| Quality CV | Pill-Defects | Real labeled images used to train quality model v3 |
| Expiry OCR/CV | expiration-date-detection | Expiry date detection models and sample images |
| Expiry OCR/CV | OCR_Expiration_Date | Dot-matrix `.traineddata` models and test images |
| Expiry OCR/CV | Automated-expiry-date-detection-system | Automated expiry flow and OCR helpers |
| Temperature | ml_temperature_anomaly | IsolationForest/EllipticEnvelope/OneClassSVM logic |
| Temperature | NAB (ambient_temperature_system_failure) | Real temperature series used to train model v1 |
| Inventory | inventory_optimization_replenishment | EOQ, safety stock, reorder optimizer (imported) |
| Storage/RBAC | pharmacentral_project | Django model and RBAC patterns |
| Storage/RBAC | AI-Pharmacy-Management-System | FEFO, expiry, audit rules |
| Core | LangGraph | Alert workflow graph |

Trained weights are stored in `core/var/models/` (quality_model_*.joblib,
temperature_model_*.joblib) and selected by the `active_*.joblib` link. Weights
are not committed; they are created by the retraining loop or downloaded by
`scripts/download_dataset.py`.

## Known limits

- Hardware: only HTTP sensor readings and camera/image uploads are supported in
  this build. Native Bluetooth/USB transport drivers are not implemented
  (BLOCKED).
- CCTV support means RTSP/IP stream URLs only; proprietary camera SDKs are not
  supported.
- Push notifications (web push) are not implemented; alerts are in-app + email.
- VLA, conversational AI, memory, MCP plugins, BYOD import/export, BYOK are not
  implemented.
- MVTec AD and Roboflow datasets need external download/API keys; not committed.
