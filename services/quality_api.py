"""
Quality CV API (port 8101) — Smart Medicine Storage, Quality Monitoring & Expiry Alerting.

Wraps reusable subsystem code from:
  - computer-vision-quality-control: app/core/preprocessor.py (validate/decode/
    denoise/CLAHE/letterbox), app/core/config.py (MVTec categories + defect labels),
    app/core/model.py (YOLO wrapper when weights exist).
  - Major-Project-B-Tech: blister/tablet defect taxonomy (broken/missing/crack/
    contamination) for pill/strip/blister inspection.

If a fine-tuned YOLO checkpoint is not present (the source repo ships no weights),
the service uses the trained scikit-learn artifact activated in the Django admin
retraining loop. Before any retraining, a deterministic OpenCV defect heuristic
(also built on the subsystem preprocessing) is used so the API is always usable.
"""
import io
import logging
import os
import sys
from datetime import date, datetime
from pathlib import Path

import cv2
import joblib
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EVIDENCE_DIR, LOG_DIR, MODELS_DIR, fixed_cv_json, risk_from_expiry, save_evidence  # noqa: E402
from telemetry import (  # noqa: E402
    configure_logging,
    record_cv_frame,
    set_attribute as set_span_attribute,
    setup_fastapi_telemetry,
)

configure_logging("smartmed-quality", LOG_DIR / "quality_api.log")
logger = logging.getLogger("quality_api")

ROOT = Path(__file__).resolve().parent.parent
CV_REPO = ROOT / "computer-vision-quality-control"
SOURCE_REPO = "computer-vision-quality-control + Major-Project-B-Tech"

# --- Import reusable subsystem preprocessing (conflict-isolated) ---------------
SUBSYSTEM_READY = False
SUPPORTED_CATEGORIES = ["pill", "capsule", "strip", "blister", "bottle", "metal_nut"]
DEFECT_CLASSES = [
    "bent", "broken", "color", "contamination", "crack", "cut", "defect",
    "faulty_imprint", "hole", "missing", "poke", "print", "scratch", "squeeze", "thread",
]
_preprocess_ok = False
try:
    if str(CV_REPO) not in sys.path:
        sys.path.append(str(CV_REPO))
    from app.core.config import settings as cv_settings  # type: ignore

    from app.core.preprocessor import preprocess as subsystem_preprocess  # type: ignore

    SUPPORTED_CATEGORIES = sorted(set(list(cv_settings.supported_categories) + ["pill", "strip", "blister"]))
    DEFECT_CLASSES = list(cv_settings.defect_class_names)
    _preprocess_ok = True
    SUBSYSTEM_READY = True
    logger.info("Loaded computer-vision-quality-control preprocessor + config")
except Exception as exc:  # pragma: no cover - fallback path
    logger.warning("Subsystem preprocessor import failed (%s); using OpenCV fallback", exc)


def preprocess_image(image_bytes: bytes):
    """Reuse subsystem preprocessor when available; fallback keeps same pipeline."""
    if _preprocess_ok:
        try:
            arr, _mime = subsystem_preprocess(image_bytes)
            return arr
        except Exception as exc:
            logger.info("Subsystem preprocess rejected image (%s); trying fallback decode", exc)
            raise HTTPException(status_code=422, detail=str(exc))
    nparr = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(status_code=422, detail="Could not decode image")
    img = cv2.fastNlMeansDenoisingColored(img, None, 5, 5, 7, 21)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
    img = cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2BGR)
    return cv2.resize(img, (640, 640))


# --- Feature extraction used for training + inference of sklearn model --------
def extract_features(bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr
    small = cv2.resize(gray, (64, 64))
    hist = cv2.calcHist([small], [0], None, [32], [0, 256]).flatten()
    hist = hist / (hist.sum() + 1e-6)
    edges = cv2.Canny(small, 50, 150)
    edge_density = float(edges.mean() / 255.0)
    dark = float((small < 60).mean())
    bright = float((small > 220).mean())
    std = float(small.std() / 255.0)
    lap = float(cv2.Laplacian(small, cv2.CV_64F).var() / 1000.0)
    # coarse 4x4 grid means for spatial defects (cracks/missing pills)
    grid = cv2.resize(small, (4, 4), interpolation=cv2.INTER_AREA).flatten() / 255.0
    return np.concatenate([hist, [edge_density, dark, bright, std, lap], grid]).astype(np.float32)


def active_quality_model():
    """Return (model, ModelVersion metadata) for the currently active artifact."""
    active_link = MODELS_DIR / "active_quality.joblib"
    meta_file = MODELS_DIR / "active_quality.json"
    if not active_link.exists():
        return None, None
    try:
        bundle = joblib.load(active_link)
        meta = {}
        if meta_file.exists():
            import json

            meta = json.loads(meta_file.read_text())
        return bundle, meta
    except Exception as exc:
        logger.error("Could not load active quality model: %s", exc)
        return None, None


def heuristic_defect(preprocessed: np.ndarray) -> tuple[bool, str, float, list]:
    """OpenCV inspection heuristic: detects cracks, foreign spots, color anomalies."""
    gray = cv2.cvtColor(preprocessed, cv2.COLOR_BGR2GRAY)
    center = gray[80:560, 80:560]  # ignore letterbox padding
    edges = cv2.Canny(center, 40, 120)
    edge_density = float(edges.mean() / 255.0)
    dark_ratio = float((center < 45).mean())
    bright_ratio = float((center > 245).mean())
    # connected dark blobs (contamination / broken pill fragments)
    _, thresh = cv2.threshold(center, 45, 255, cv2.THRESH_BINARY_INV)
    contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    small_blobs = [c for c in contours if 15 < cv2.contourArea(c) < 4000]
    box = cv2.boundingRect(max(small_blobs, key=cv2.contourArea)) if small_blobs else None

    defect = False
    dtype = "none"
    conf = 0.90
    if dark_ratio > 0.015 or len(small_blobs) >= 3:
        defect, dtype, conf = True, "contamination", min(0.96, 0.70 + dark_ratio * 4 + 0.03 * len(small_blobs))
    elif edge_density > 0.045:
        defect, dtype, conf = True, "crack", min(0.93, 0.62 + edge_density * 5)
    elif bright_ratio > 0.35:
        defect, dtype, conf = True, "faulty_imprint", min(0.85, 0.55 + bright_ratio * 0.4)
    detections = []
    if defect and box:
        x, y, w, h = box
        detections.append({"defect_type": dtype, "confidence": round(conf, 4),
                           "bounding_box": {"x1": x + 80, "y1": y + 80, "x2": x + w + 80, "y2": y + h + 80}})
    return defect, dtype, round(conf, 4), detections


app = FastAPI(title="Quality CV API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
setup_fastapi_telemetry(app, "smartmed-quality")


@app.get("/health")
def health():
    model, meta = active_quality_model()
    return {
        "status": "healthy",
        "subsystem_preprocessor": SUBSYSTEM_READY,
        "active_model": meta.get("name") if meta else "opencv-heuristic",
        "active_model_version": meta.get("version") if meta else None,
        "categories": SUPPORTED_CATEGORIES,
        "source_repo": SOURCE_REPO,
    }


@app.get("/categories")
def categories():
    return {"categories": SUPPORTED_CATEGORIES, "total": len(SUPPORTED_CATEGORIES), "source_repo": SOURCE_REPO}


@app.post("/api/quality/predict")
async def predict_quality(
    file: UploadFile = File(...),
    category: str = Form("pill"),
    batch_expiry: str = Form(None),
    batch_id: str = Form(None),
):
    cat = (category or "pill").strip().lower()
    if cat not in SUPPORTED_CATEGORIES:
        cat = "pill"
    import time

    started = time.perf_counter()
    image_bytes = await file.read()
    if not image_bytes:
        raise HTTPException(status_code=422, detail="Empty upload")
    preprocessed = preprocess_image(image_bytes)
    ext = Path(file.filename or "evidence.png").suffix or ".png"
    evidence = save_evidence(image_bytes, ext)

    model_bundle, meta = active_quality_model()
    detections = []
    if model_bundle is not None:
        clf = model_bundle["model"] if isinstance(model_bundle, dict) else model_bundle
        classes = model_bundle.get("classes", ["pass", "defect"]) if isinstance(model_bundle, dict) else ["pass", "defect"]
        feats = extract_features(preprocessed).reshape(1, -1)
        if hasattr(clf, "predict_proba"):
            proba = clf.predict_proba(feats)[0]
            pred_idx = int(np.argmax(proba))
            confidence = float(proba[pred_idx])
        else:
            pred = int(clf.predict(feats)[0])
            pred_idx = classes.index(pred) if pred in classes else (1 if pred else 0)
            confidence = 0.85
        label = str(classes[pred_idx]).lower()
        defect = label in ("defect", "bad", "1", "true", "fail")
        dtype = "model_defect" if defect else "none"
        if defect:
            detections = [{"defect_type": dtype, "confidence": round(confidence, 4)}]
        model_status = "defect" if defect else "pass"
        model_version = meta.get("version") if meta else None
        active_name = meta.get("name") if meta else "active_quality"
    else:
        defect, dtype, confidence, detections = heuristic_defect(preprocessed)
        # color/type anomaly for pills & strips: strong color shift
        hsv = cv2.cvtColor(preprocessed, cv2.COLOR_BGR2HSV)
        sat = float(hsv[80:560, 80:560, 1].mean())
        if not defect and sat > 120:
            defect, dtype, confidence = True, "color", 0.72
            detections = [{"defect_type": dtype, "confidence": confidence}]
        model_status = "defect" if defect else "pass"
        model_version = "opencv-heuristic-v1"
        active_name = "opencv-heuristic"

    expiry = None
    risk = "Normal"
    if batch_expiry:
        try:
            expiry = date.fromisoformat(batch_expiry[:10])
        except Exception:
            expiry = None
    if defect:
        risk = "Quality Review Required"
    elif expiry:
        risk = risk_from_expiry(expiry)

    text = (
        f"category={cat} defect_detected={str(defect).lower()} defect_type={dtype} "
        f"model={active_name} batch={batch_id or 'n/a'}"
    )
    payload = fixed_cv_json(
        status=model_status,
        confidence=confidence,
        evidence_image=evidence,
        extracted_text=text,
        expiry_date=expiry.isoformat() if expiry else None,
        risk=risk,
        source_repo=SOURCE_REPO,
        category=cat,
        defect_detected=bool(defect),
        defect_type=dtype,
        detections=detections,
        model_version=model_version,
        checked_at=datetime.utcnow().isoformat(),
    )
    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    set_span_attribute("smartmed.batch_id", batch_id)
    set_span_attribute("cv.category", cat)
    set_span_attribute("cv.latency_ms", latency_ms)
    set_span_attribute("cv.confidence", float(confidence))
    set_span_attribute("cv.defect_detected", bool(defect))
    record_cv_frame("smartmed-quality", defect=bool(defect), batch_id=batch_id)
    logger.info(
        "quality predict",
        extra={
            "event": "cv_quality", "category": cat, "batch_id": batch_id,
            "defect_detected": bool(defect), "confidence": float(confidence),
            "cv_latency_ms": latency_ms, "status": model_status,
        },
    )
    return payload


@app.post("/api/quality/train-features")
async def train_features_placeholder():
    """Training is orchestrated by the Django retraining loop (shared artifact)."""
    return {"status": "ok", "detail": "Use core /api/retrain/ endpoints; artifacts load from shared models dir."}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("QUALITY_PORT", "8101")))
