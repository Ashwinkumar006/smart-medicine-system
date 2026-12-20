# Integration Map — Smart Medicine Storage, Quality Monitoring & Expiry Alerting System

Single repository: `smart-medicine-system` (this repo). The 9 source repos are kept
in place at the repository root (the requested `subsystems/` folder did not exist;
no subsystem code was moved or deleted). Each source repo is credited below.

System name: **Smart Medicine Storage, Quality Monitoring & Expiry Alerting System Using ML**

Deployment layout:

- `core/` — Django 5 + DRF main system (auth/RBAC, generic models, risk engine,
  LangGraph alert automation, retraining loop, reports, PWA web UI).
- `services/` — FastAPI services that wrap subsystem code:
  - `quality_api.py` (port 8101) — CV quality / defect detection.
  - `expiry_api.py` (port 8102) — expiry OCR + CV extraction.
  - `temperature_api.py` (port 8103) — temperature anomaly detection.
  - `inventory_api.py` (port 8104) — replenishment / inventory optimization.
- Dependency conflicts are isolated with one requirements file per service
  (`services/requirements/*.txt`) so subsystem pins never clash in one environment.

Fixed CV/OCR API JSON contract used by both `quality_api` and `expiry_api`:

```json
{
  "status": "pass | defect | ok | review",
  "confidence": 0.0,
  "evidence_image": "evidence/<file>",
  "extracted_text": "...",
  "expiry_date": "YYYY-MM-DD or null",
  "risk": "Normal | Expiring Soon | Critical | Expired | Quality Review Required",
  "source_repo": "repo names credited"
}
```

---

## 1. `AI-Pharmacy-Management-System` (storage subsystem)

- **Purpose:** MERN pharmacy management system: batch/FEFO inventory, GST billing,
  expiry cron (`ExpiryBill`), audit/activity logs, reorder forecasting, email utilities,
  OCR purchase bills, RBAC roles.
- **Usable code:** `backend/cronJobs/expiryCheck.js` (expiry sweep logic),
  `backend/controllers/InventoryController.js` (batch + FEFO allocation rules),
  `backend/models/Inventory.js` (batch schema fields), `backend/utils/emailService.js`
  (email alert pattern), `backend/middleware/activityLogger.js` + `ActivityLog.js`
  (audit trail), `backend/controllers/forecastController.js` (reorder logic),
  `backend/middleware/rbacMiddleware.js` (Admin/Manager/User role model).
- **Entry point:** `backend/server.js` (Node/Express, needs MongoDB Atlas + Gemini key).
- **Dependencies:** Node 22, Express, Mongoose, Socket.IO, `@google/genai`, MongoDB.
- **Dataset / weights:** none stored in repo (seed script
  `backend/seed_comprehensive_production_data.js`).
- **What we reuse:** Batch field model, FEFO allocation rule, expiry sweep flow,
  audit log concept, email notification pattern, RBAC role hierarchy (mapped to
  Admin / Store Manager / Viewer).
- **What we wrap as API:** no direct runtime import (Node vs Python). Its rules are
  implemented in the Django core and its email/expiry behavior is exercised by the
  Django alert workflow. Node backend is kept untouched.
- **Conflicts:** MongoDB/Node stack conflicts with Django/Python; we keep it as a
  reference implementation and do not run it in docker-compose.

## 2. `pharmacentral_project` (storage subsystem)

- **Purpose:** Django + DRF pharmacy inventory with expiry/low-stock alerts, sales,
  customers, debtors, audit log, Bootstrap templates.
- **Usable code:** `pharmacentral/inventory/models.py` (`Drug.days_until_expiry`,
  `Drug.status`, `AuditLog`), `serializers.py`, `api_views.py` (`low_stock`,
  `expired` actions), `api_urls.py`, `settings.py` conventions, `fixtures/initial_data.json`.
- **Entry point:** `pharmacentral/manage.py runserver`.
- **Dependencies:** Django 4.2–5.0, DRF, reportlab, SQLite.
- **Dataset / weights:** `inventory/fixtures/initial_data.json` (seed medicines),
  `db.sqlite3` (demo data, left untouched).
- **What we reuse:** Django project conventions, `days_until_expiry` / status
  properties, DRF ViewSet patterns, audit log model shape.
- **What we wrap as API:** the new `core/` Django project follows its conventions and
  exposes superset REST APIs. The original project is left unchanged.
- **Conflicts:** Django 4.2 pin vs newer Django needed for Python 3.12. Our core uses
  Django 5; subsystem files are not imported, so no conflict.

## 3. `inventory_optimization_replenishment` (storage subsystem)

- **Purpose:** Pharma inventory optimization — EOQ, safety stock, reorder point,
  multi-echelon policy, demand forecasting (Prophet/ARIMA), synthetic data generator.
- **Usable code:** `src/optimization/inventory_optimizer.py` (`InventoryOptimizer`:
  EOQ, safety stock, ROP, policy), `src/forecasting/demand_forecaster.py`,
  `src/utils/data_generator.py`, `src/api/inventory_api.py` (ERP endpoint shapes).
- **Entry point:** `app.py` (Dash, port 8000) or `src/api/inventory_api.py` (FastAPI).
- **Dependencies:** pandas/numpy/scipy, prophet, statsmodels, mlflow, dash, pyspark
  (heavy Spark/MLflow pins not needed at runtime).
- **Dataset / weights:** synthetic generator only (no stored dataset).
- **What we reuse:** `InventoryOptimizer` class imported directly by
  `services/inventory_api.py`; EOQ/safety-stock/ROP formulas power the core
  replenishment report and API.
- **What we wrap as API:** `services/inventory_api.py` (port 8104):
  `/api/v1/optimization/calculate-eoq`, `/safety-stock`, `/inventory-policy`,
  `/api/v1/reorder/recommendations` (uses real optimizer on posted stock rows).
- **Conflicts:** its requirements pin fastapi 0.108 / pydantic 2.5 / pyspark; isolated
  in `services/requirements/inventory.txt` (only pandas/numpy/scipy/fastapi needed).

## 4. `computer-vision-quality-control` (quality subsystem)

- **Purpose:** FastAPI + YOLOv8 + OpenCV manufacturing defect detection, 15 MVTec
  categories including `pill` and `capsule`, CLAHE/denoise/letterbox preprocessing,
  graceful fallback when weights are missing.
- **Usable code:** `app/core/preprocessor.py` (validate/decode/denoise/CLAHE/letterbox),
  `app/core/model.py` (`QualityControlModel` YOLO wrapper), `app/core/config.py`
  (categories + defect class names), `app/schemas/prediction.py`,
  `scripts/train.py`, `scripts/download_dataset.py`, `tests/`.
- **Entry point:** `start.py` / `app/main.py` (port 8007).
- **Dependencies:** fastapi, ultralytics, torch, opencv-python-headless, slowapi.
- **Dataset / weights:** `models/.gitkeep` only — no weights committed; no dataset
  committed (downloaded via `scripts/download_dataset.py` from MVTec AD).
- **What we reuse:** `preprocessor.preprocess()` imported directly for validation +
  CLAHE/denoise/letterbox; category list, defect labels, YOLO wrapper imported when
  weights exist. Default classifier is an OpenCV feature model retrained in the
  admin retraining loop (scikit-learn RandomForest), so the service works without
  downloading multi-GB weights.
- **What we wrap as API:** `services/quality_api.py` (port 8101): `POST /api/quality/predict`
  (fixed JSON contract), `GET /api/quality/health`, `GET /api/quality/categories`.
  Also adds `category=strip` for blister/strip checks.
- **Conflicts:** repo pins torch 2.8 / numpy 2.1 / fastapi 0.135 — isolated in
  `services/requirements/quality.txt`; we run without torch unless YOLO weights exist.

## 5. `Major-Project-B-Tech` (quality subsystem)

- **Purpose:** YOLOv7 blister package and tablet defect detection (broken, missing,
  cracked pills, foreign objects).
- **Usable code:** `src code/yolov7_training.ipynb` (training pipeline, augmentation,
  hyperparameters, results: 0.919 blister confidence, 0.932 defect confidence),
  `data/dataset_links.txt` (Roboflow dataset recipes), `README.md` (defect taxonomy).
- **Entry point:** notebook (YOLOv7 training, external `WongKinYiu/yolov7` clone).
- **Dependencies:** YOLOv7, PyTorch, Roboflow, GPU.
- **Dataset / weights:** no local images/weights; Roboflow download recipes in
  `data/dataset_links.txt`.
- **What we reuse:** blister/pill defect taxonomy (broken pill, missing pill,
  cracked pill, foreign object → mapped to defect classes `broken`, `missing`,
  `crack`, `contamination`), input category semantics for strip/blister checks.
- **What we wrap as API:** via `services/quality_api.py` category `strip`/`pill`
  with the shared fixed JSON contract and `source_repo` credit.
- **Conflicts:** needs external YOLOv7 repo + GPU; not executed locally.

## 6. `ml_temperature_anomaly` (quality / temperature subsystem)

- **Purpose:** Unsupervised temperature anomaly detection notebook (office temperature
  data, >7k rows, 2013–2014, Fahrenheit→Celsius) with KMeans, DBSCAN,
  EllipticEnvelope, IsolationForest, OneClassSVM, seasonal decomposition.
- **Usable code:** `temperature_anomaly_detection.ipynb` (feature engineering:
  hour/daylight/weekday one-hot, StandardScaler + IsolationForest / OneClassSVM /
  EllipticEnvelope logic).
- **Entry point:** Jupyter notebook only.
- **Dependencies:** pandas, numpy, scikit-learn, matplotlib, seaborn (notebook).
- **Dataset / weights:** `temperature_failure.csv` referenced but not committed.
- **What we reuse:** exact feature-engineering and three algorithms ported into
  `services/temperature_api.py` plus threshold rules from industry config.
- **What we wrap as API:** `services/temperature_api.py` (port 8103):
  `POST /api/temperature/check` (value + optional history, returns anomaly + risk),
  `POST /api/temperature/train` (fits/scales IsolationForest on uploaded history CSV).
- **Conflicts:** notebook uses matplotlib/seaborn and old sklearn 0.23; the service
  uses current scikit-learn without plotting dependencies.

## 7. `expiration-date-detection` (expiry subsystem)

- **Purpose:** Delhaize expiry-date detection API: FCOS detector + DMY recognizer
  networks + Tesseract OCR, FastAPI routes and webcam stream.
- **Usable code:** `Utils/ocr.py` (`detect`, `detect2` using pytesseract confidence
  filtering), `Utils/routes.py` (`POST /API` upload flow), `Utils/model.py`,
  `DMY/dt_and_rec.py`, `FCOS/*`, `sample_data/exp_date.jpg` (sample image),
  `templates/`, `app.py`.
- **Entry point:** `app.py` / `main.py` (FastAPI, port 8000/127.0.0.2).
- **Dependencies:** fastapi 0.78, torch, pytesseract, opencv 4.5, hydra. No weight
  files committed in the repo (`FCOS`/`DMY` load paths expected outside git).
- **What we reuse:** `Utils.ocr.detect2()` imported directly for Tesseract OCR on
  the uploaded image; route/upload flow shape; sample images for tests.
- **What we wrap as API:** `services/expiry_api.py` (port 8102): `POST /api/expiry/scan`
  (fixed JSON contract) combining imported `detect2`, preprocessing, and expiry-date
  parsing with risk classification.
- **Conflicts:** old fastapi 0.78 / opencv 4.5.5 / pinned torch wheel URL; isolated
  in `services/requirements/expiry.txt`, only pytesseract+opencv used at runtime.

## 8. `OCR_Expiration_Date` (expiry subsystem)

- **Purpose:** JPL/DHS dot-matrix medicine label OCR: OpenCV preprocessing pipeline,
  Tesseract LSTM ensemble with 8 custom `.traineddata` models, test images, accuracy
  results, custom dot-matrix font dataset.
- **Usable code:** `Image_Processing/ocr_preprocess.py` + `ocr_preprocess_image.py`
  (grayscale, Otsu, deskew, density fix), `OCR_Ensemble/tesseract_ensemble.py`
  (multi-model confidence-weighted voting), 8 trained models:
  `OCR_Ensemble/*.traineddata` (5x5_Dots, DisplayDots, DotMatrix, Dotrice, LCDDot,
  Orario, Transit, dotOCRDData1), `dot_training_text.txt`, `Custom_Dot_Matrix_Dataset/`
  (0-9, A-Z classes), `Results/*.csv` (accuracy reports), `Testing_Framework/images.zip`
  (75 real dot-matrix label images with ground truth).
- **Entry point:** CLI scripts (`ocr_preprocess.py -i -o`, `tesseract_ensemble.py -i -o`).
- **Dependencies:** Python 3, OpenCV, Pillow, Tesseract 5 with `tessdata` traineddata.
- **Dataset / weights:** 8 `.traineddata` model files (~large binary) + custom
  dot-matrix dataset + `Testing_Framework/images.zip` sample images.
- **What we reuse:** preprocessing pipeline (deskew/Otsu), custom traineddata files
  via `TESSDATA_PREFIX` for dot-matrix expiry labels, multi-pass Tesseract voting
  approach, and its `Testing_Framework` images for tests.
- **What we wrap as API:** `services/expiry_api.py` (port 8102): runs default
  Tesseract + dot-matrix traineddata when available, ensembles text, extracts expiry.
- **Conflicts:** repo has huge assets (2 GB) and no Python package; only cv2 +
  pytesseract needed, shared with expiry service requirements.

## 9. `Automated-expiry-date-detection-system` (expiry subsystem)

- **Purpose:** Streamlit + Gemini expiry detection and warehouse stock log app
  (image scan, barcode via pyzbar, manual validation, stock log CSV, dashboard).
- **Usable code:** `app.py` (expiry status thresholds: `<0` expired, `<30` expiring
  soon; Gemini prompt schema `detected_expiry`, `days_until_expiry`, `status`,
  `recommendation`; category shelf-life validation rules).
- **Entry point:** `streamlit run app.py`.
- **Dependencies:** streamlit, google-generativeai, pandas, pyzbar, opencv, pillow.
- **Dataset / weights:** none (writes `stock_log.csv` at runtime).
- **What we reuse:** expiry status rules (0/30 day boundaries), JSON result schema
  and validation rules (expiry > mfg, expired rejection), category-aware checks.
- **What we wrap as API:** via `services/expiry_api.py` output shape and Django risk
  engine; no Gemini key needed (local Tesseract is the primary OCR engine).
- **Conflicts:** requires Gemini API key + streamlit; not run in docker-compose.

---

## Dependency conflict resolution summary

| Area | Conflicting pin in source repo | Resolution |
|---|---|---|
| CV quality | torch 2.8 / numpy 2.1.1 / fastapi 0.135 | `services/requirements/quality.txt`; runtime uses OpenCV/sklearn without torch |
| Expiry DL | fastapi 0.78 / opencv 4.5.5 / torch old wheel | `services/requirements/expiry.txt`; only pytesseract/opencv used |
| Inventory | pyspark 3.5 / prophet / mlflow / pydantic 2.5 | `services/requirements/inventory.txt`; optimizer needs pandas/numpy/scipy only |
| Storage (Node/Django) | MongoDB/Node vs Django 4.2 | not co-installed; Django core reuses patterns and models |
| Core | Django 5, DRF, langgraph, reportlab | `requirements-core.txt` |
