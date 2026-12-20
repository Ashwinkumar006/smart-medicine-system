"""
Temperature Anomaly API (port 8103) — Smart Medicine Storage, Quality Monitoring & Expiry Alerting.

Wraps the algorithms from ml_temperature_anomaly/temperature_anomaly_detection.ipynb:
  - feature engineering: hour, daylight flag, weekday, weekday one-hot
  - StandardScaler + EllipticEnvelope / IsolationForest / OneClassSVM
  - Fahrenheit -> Celsius conversion as in the notebook
  - seasonal residual bounds check as a supporting rule

Also applies industry-config temperature limits (min/max) supplied by the core.
"""
import logging
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sklearn import preprocessing
from sklearn.covariance import EllipticEnvelope
from sklearn.ensemble import IsolationForest
from sklearn.svm import OneClassSVM

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import LOG_DIR, MODELS_DIR  # noqa: E402
from telemetry import (  # noqa: E402
    configure_logging,
    record_hardware_reading,
    set_attribute as set_span_attribute,
    setup_fastapi_telemetry,
)

configure_logging("smartmed-temperature", LOG_DIR / "temperature_api.log")
logger = logging.getLogger("temperature_api")
SOURCE_REPO = "ml_temperature_anomaly"


def build_features(ts: datetime, value_c: float) -> list:
    """Feature engineering from the ml_temperature_anomaly notebook."""
    hours = ts.hour
    daylight = 1 if 7 <= hours <= 22 else 0
    dow = ts.weekday()
    weekday = 1 if dow < 5 else 0
    onehot = [1 if dow == i else 0 for i in range(7)]
    return [value_c, hours, daylight, weekday] + onehot


class TemperatureCheck(BaseModel):
    value: float
    unit: str = "C"
    timestamp: str | None = None
    min_temp: float = 2.0
    max_temp: float = 8.0
    history: list[float] = []
    storage_unit: str | None = None


app = FastAPI(title="Temperature Anomaly API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
setup_fastapi_telemetry(app, "smartmed-temperature")


def load_active_temp_model():
    path = MODELS_DIR / "active_temperature.joblib"
    if path.exists():
        try:
            return joblib.load(path)
        except Exception as exc:
            logger.warning("Could not load active temperature model: %s", exc)
    return None


def fit_models(history_c: list[float], timestamps: list[datetime] | None = None, contamination: float = 0.01):
    """Fit the three notebook algorithms on a history window."""
    n = len(history_c)
    now = datetime.utcnow()
    if timestamps and len(timestamps) == n:
        rows = [build_features(t, v) for t, v in zip(timestamps, history_c)]
    else:
        # spread synthetic past timestamps hourly to give time features
        rows = [build_features(now.replace(hour=(now.hour - (n - i)) % 24), v) for i, v in enumerate(history_c)]
    X = np.array(rows, dtype=float)
    scaler = preprocessing.StandardScaler().fit(X)
    Xs = scaler.transform(X)
    cont = max(min(contamination, 0.2), 0.001)
    iso = IsolationForest(contamination=cont, random_state=42).fit(Xs)
    env = EllipticEnvelope(contamination=cont, random_state=42).fit(Xs[:, :2])
    svm = OneClassSVM(nu=0.95 * cont, gamma="scale").fit(Xs)
    return {"scaler": scaler, "isolation_forest": iso, "elliptic_envelope": env, "one_class_svm": svm, "contamination": cont}


def evaluate_point(models: dict, ts: datetime, value_c: float) -> dict:
    x = np.array([build_features(ts, value_c)], dtype=float)
    xs = models["scaler"].transform(x)
    votes = []
    if models.get("isolation_forest") is not None:
        votes.append(int(models["isolation_forest"].predict(xs)[0] == -1))
    if models.get("elliptic_envelope") is not None:
        votes.append(int(models["elliptic_envelope"].predict(xs[:, :2])[0] == -1))
    if models.get("one_class_svm") is not None:
        votes.append(int(models["one_class_svm"].predict(xs)[0] == -1))
    anomaly_votes = sum(votes)
    anomaly = anomaly_votes >= 2
    confidence = 0.55 + 0.15 * anomaly_votes
    return {"anomaly": anomaly, "votes": votes, "confidence": min(confidence, 0.99)}


@app.get("/health")
def health():
    return {"status": "healthy", "algorithms": ["IsolationForest", "EllipticEnvelope", "OneClassSVM"],
            "active_model": (MODELS_DIR / "active_temperature.joblib").exists(), "source_repo": SOURCE_REPO}


@app.post("/api/temperature/check")
def check_temperature(req: TemperatureCheck):
    value_c = (req.value - 32) * 5 / 9 if req.unit.upper().startswith("F") else req.value
    ts = datetime.utcnow()
    if req.timestamp:
        try:
            ts = datetime.fromisoformat(req.timestamp.replace("Z", "+00:00")).replace(tzinfo=None)
        except Exception:
            pass
    threshold_breach = value_c < req.min_temp or value_c > req.max_temp
    history = [((v - 32) * 5 / 9 if req.unit.upper().startswith("F") else v) for v in req.history]
    model = load_active_temp_model()
    ml_result = {"anomaly": False, "votes": [0, 0, 0], "confidence": 0.5, "model": "threshold-only"}
    if model is not None:
        ml_result = evaluate_point(model, ts, value_c)
        ml_result["model"] = "active_temperature"
    elif len(history) >= 20:
        fitted = fit_models(history)
        ml_result = evaluate_point(fitted, ts, value_c)
        ml_result["model"] = "online-fit-3-algorithms"
    # z-score supporting check against provided history
    zscore = 0.0
    if len(history) >= 5:
        arr = np.array(history)
        std = float(arr.std()) or 0.5
        zscore = abs(value_c - float(arr.mean())) / std
    anomaly = bool(threshold_breach or ml_result["anomaly"] or (zscore > 3.5))
    risk = "Quality Review Required" if anomaly else "Normal"
    status = "anomaly" if anomaly else "normal"
    confidence = max(ml_result["confidence"], 0.95 if threshold_breach else 0.0)
    if threshold_breach and ml_result["model"] == "threshold-only":
        confidence = max(confidence, 0.97)
    set_span_attribute("smartmed.storage_unit", req.storage_unit)
    set_span_attribute("hardware.anomaly", anomaly)
    set_span_attribute("hardware.value_c", round(float(value_c), 3))
    record_hardware_reading("smartmed-temperature", breach=anomaly, unit=req.storage_unit or "")
    logger.info(
        "temperature check",
        extra={
            "event": "hardware_reading", "storage_unit": req.storage_unit,
            "value_c": round(float(value_c), 3), "anomaly": anomaly,
            "threshold_breach": threshold_breach, "confidence": round(float(confidence), 4),
        },
    )
    if anomaly:
        logger.warning(
            "hardware breach",
            extra={"event": "hardware_breach", "storage_unit": req.storage_unit,
                   "value_c": round(float(value_c), 3), "risk": risk},
        )
    return {
        "status": status,
        "confidence": round(float(confidence), 4),
        "evidence_image": None,
        "extracted_text": f"value_c={value_c:.2f} limits=[{req.min_temp},{req.max_temp}] zscore={zscore:.2f}",
        "expiry_date": None,
        "risk": risk,
        "source_repo": SOURCE_REPO,
        "value_c": round(value_c, 3),
        "threshold_breach": threshold_breach,
        "anomaly": anomaly,
        "votes": ml_result.get("votes", []),
        "algorithm": ml_result.get("model"),
        "zscore": round(zscore, 3),
        "timestamp": ts.isoformat(),
    }


@app.post("/api/temperature/train")
def train_temperature(file: UploadFile = File(...)):
    """Train/update IsolationForest+EllipticEnvelope+OneClassSVM from a CSV (timestamp,value or value)."""
    raw = file.file.read()
    tmp = Path(tempfile.mkstemp(suffix=".csv")[1])
    tmp.write_bytes(raw)
    try:
        df = pd.read_csv(tmp)
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"Could not read CSV: {exc}")
    tmp.unlink(missing_ok=True)
    cols = {c.lower(): c for c in df.columns}
    value_col = cols.get("value") or cols.get("temperature") or df.columns[0]
    values = pd.to_numeric(df[value_col], errors="coerce").dropna().tolist()
    if len(values) < 20:
        raise HTTPException(status_code=422, detail="Need at least 20 numeric rows")
    # notebook originally reads Fahrenheit data -> convert if values look like F
    if max(values) > 45:
        values = [(v - 32) * 5 / 9 for v in values]
    ts_list = None
    if "timestamp" in cols:
        parsed = pd.to_datetime(df[cols["timestamp"]], errors="coerce")
        ts_list = [p.to_pydatetime() for p in parsed.dropna().tolist()][: len(values)]
        if len(ts_list) != len(values):
            ts_list = None
    fitted = fit_models(values, ts_list)
    artifact_path = MODELS_DIR / f"temperature_model_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}.joblib"
    joblib.dump(fitted, artifact_path)
    return {"status": "trained", "rows": len(values), "artifact": artifact_path.name,
            "algorithms": ["IsolationForest", "EllipticEnvelope", "OneClassSVM"], "source_repo": SOURCE_REPO}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("TEMPERATURE_PORT", "8103")))
