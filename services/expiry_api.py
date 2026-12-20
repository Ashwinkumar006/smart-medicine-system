"""
Expiry OCR/CV API (port 8102) — Smart Medicine Storage, Quality Monitoring & Expiry Alerting.

Wraps reusable subsystem code from:
  - expiration-date-detection: Utils/ocr.py `detect2` (Tesseract OCR) and the
    `POST /API` upload flow from Utils/routes.py.
  - OCR_Expiration_Date: Image_Processing/ocr_preprocess.py pipeline (grayscale,
    Otsu threshold, deskew via minAreaRect) + OCR_Ensemble custom dot-matrix
    `.traineddata` models (used via TESSDATA_PREFIX when compatible) + ensemble
    confidence voting.
  - Automated-expiry-date-detection-system: expiry status boundaries (<0 expired,
    <=30 expiring soon) and result schema fields.

Returns the fixed CV/OCR JSON contract:
{status, confidence, evidence_image, extracted_text, expiry_date, risk, source_repo}
"""
import importlib.util
import logging
import os
import re
import sys
from calendar import monthrange
from datetime import date, datetime
from pathlib import Path

import cv2
import numpy as np
import pytesseract
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import LOG_DIR, fixed_cv_json, risk_from_expiry, save_evidence  # noqa: E402
from telemetry import (  # noqa: E402
    configure_logging,
    record_expiry_confirmed,
    set_attribute as set_span_attribute,
    setup_fastapi_telemetry,
)

configure_logging("smartmed-expiry", LOG_DIR / "expiry_api.log")
logger = logging.getLogger("expiry_api")

ROOT = Path(__file__).resolve().parent.parent
EXPIRY_REPO = ROOT / "expiration-date-detection"
OCR_REPO = ROOT / "OCR_Expiration_Date"
SOURCE_REPO = "expiration-date-detection + OCR_Expiration_Date + Automated-expiry-date-detection-system"
TESSDATA_DIR = OCR_REPO / "OCR_Ensemble"

# --- Reuse expiration-date-detection Utils/ocr.py detect2 ---------------------
SUBSYSTEM_OCR = None
try:
    spec = importlib.util.spec_from_file_location("subsystem_ocr", EXPIRY_REPO / "Utils" / "ocr.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    SUBSYSTEM_OCR = mod
    logger.info("Loaded expiration-date-detection Utils/ocr.py")
except Exception as exc:
    logger.warning("Could not load subsystem ocr.py (%s); using direct pytesseract", exc)


def preprocess_expiry_image(image_bytes: bytes) -> np.ndarray:
    """OCR_Expiration_Date preprocessing pipeline: grayscale, Otsu, deskew, upscale."""
    arr = np.frombuffer(image_bytes, np.uint8)
    image = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if image is None:
        try:
            pil = Image.open(__import__("io").BytesIO(image_bytes)).convert("RGB")
            image = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Could not decode image: {exc}")
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    inverse = cv2.bitwise_not(gray)
    gray = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    inverse = cv2.threshold(inverse, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    coords = np.column_stack(np.where(inverse > 0))
    if len(coords) > 0:
        angle = cv2.minAreaRect(coords)[-1]
        angle = -(90 + angle) if angle < -45 else -angle
        if abs(angle) < 45:
            h, w = gray.shape[:2]
            m = cv2.getRotationMatrix2D((w // 2, h // 2), angle, 1.0)
            gray = cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    # upscale small text for better OCR
    h, w = gray.shape[:2]
    if max(h, w) < 1200:
        gray = cv2.resize(gray, (w * 2, h * 2), interpolation=cv2.INTER_CUBIC)
    return gray


def run_tesseract(gray: np.ndarray) -> tuple[str, float]:
    """Run standard Tesseract plus OCR_Expiration_Date dot-matrix model if usable."""
    texts = []
    confs = []
    # Standard English + dot-matrix custom model from OCR_Expiration_Date (if valid)
    configs = ["--psm 6", "--psm 11"]
    for cfg in configs:
        try:
            data = pytesseract.image_to_data(gray, output_type=pytesseract.Output.DICT, config=cfg)
            words, cs = [], []
            for i, t in enumerate(data["text"]):
                t = (t or "").strip()
                if t and float(data["conf"][i]) > 0:
                    words.append(t)
                    cs.append(float(data["conf"][i]))
            if words:
                texts.append(" ".join(words))
                confs.append(sum(cs) / len(cs) / 100.0)
        except Exception as exc:
            logger.info("tesseract config %s failed: %s", cfg, exc)
    # dot-matrix traineddata ensemble (OCR_Expiration_Date/OCR_Ensemble)
    for lang, fname in (("dotOCRDData1", "dotOCRDData1.traineddata"), ("DotMatrix_FT_500", "DotMatrix_FT_500.traineddata")):
        if (TESSDATA_DIR / fname).exists():
            try:
                cfg = f"--tessdata-dir {TESSDATA_DIR} -l {lang} --psm 7"
                txt = pytesseract.image_to_string(Image.fromarray(gray), config=cfg).strip()
                if txt:
                    texts.append(txt)
                    confs.append(0.75)
            except Exception as exc:
                logger.info("dot-matrix model %s not usable: %s", lang, exc)
    if not texts and SUBSYSTEM_OCR is not None:
        try:
            txt = SUBSYSTEM_OCR.detect2(Image.fromarray(gray)) or ""
            if txt.strip():
                texts.append(txt.strip())
                confs.append(0.65)
        except Exception as exc:
            logger.info("subsystem detect2 failed: %s", exc)
    if not texts:
        return "", 0.0
    # choose the text containing an expiry keyword/date with best confidence
    best_idx = max(range(len(texts)), key=lambda i: (bool(parse_expiry(texts[i])), confs[i]))
    return texts[best_idx], confs[best_idx]


MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def _mk_date(y: int, m: int, d: int | None = None) -> date | None:
    try:
        if d is None:
            d = monthrange(y, m)[1]  # expiry month -> end of month
        return date(y, m, d)
    except Exception:
        return None


def parse_expiry(text: str) -> date | None:
    """Extract the most probable expiry date from OCR text."""
    if not text:
        return None
    t = text.upper().replace("O", "0") if re.search(r"EXP", text.upper()) else text.upper()
    candidates = []

    def add(d):
        if d is not None:
            candidates.append(d)

    # ISO YYYY-MM-DD / YYYY/MM/DD
    for m in re.finditer(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", t):
        add(_mk_date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    # DD/MM/YYYY or DD-MM-YYYY
    for m in re.finditer(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](20\d{2})\b", t):
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if a > 12 and b <= 12:
            add(_mk_date(y, b, a))
        elif b > 12 and a <= 12:
            add(_mk_date(y, a, b))
        else:
            add(_mk_date(y, b, a))
    # MM/YYYY or MM-YYYY
    for m in re.finditer(r"\b(\d{1,2})[-/](20\d{2})\b", t):
        add(_mk_date(int(m.group(2)), int(m.group(1))))
    # MM/YY
    for m in re.finditer(r"\b(\d{1,2})[-/](\d{2})\b", t):
        mm, yy = int(m.group(1)), int(m.group(2))
        if 1 <= mm <= 12:
            add(_mk_date(2000 + yy, mm))
    # MON YYYY / MONTH YYYY
    for m in re.finditer(r"\b(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*[\s./-]*(20\d{2})\b", t):
        add(_mk_date(int(m.group(2)), MONTHS[m.group(1).lower()[:3]]))
    # DD MON YYYY
    for m in re.finditer(r"\b(\d{1,2})[\s-]+(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*[\s,-]+(20\d{2})\b", t):
        add(_mk_date(int(m.group(3)), MONTHS[m.group(2).lower()[:3]], int(m.group(1))))
    if not candidates:
        return None
    today = date.today()
    # prefer plausible expiry dates (not far past, within 15 years)
    plausible = [d for d in candidates if today.replace(year=today.year - 1) <= d <= today.replace(year=today.year + 15)]
    pool = plausible or candidates
    # expiry is usually the latest date printed (mfg date is earlier)
    return max(pool)


app = FastAPI(title="Expiry OCR/CV API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
setup_fastapi_telemetry(app, "smartmed-expiry")


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "subsystem_ocr": SUBSYSTEM_OCR is not None,
        "traineddata_available": any(TESSDATA_DIR.glob("*.traineddata")),
        "source_repo": SOURCE_REPO,
    }


@app.post("/api/expiry/scan")
async def scan_expiry(
    file: UploadFile = File(...),
    batch_expiry: str = Form(None),
    batch_id: str = Form(None),
    warn_days: int = Form(30),
    critical_days: int = Form(7),
):
    import time

    started = time.perf_counter()
    image_bytes = await file.read()
    if not image_bytes:
        raise HTTPException(status_code=422, detail="Empty upload")
    ext = Path(file.filename or "evidence.png").suffix or ".png"
    evidence = save_evidence(image_bytes, ext)
    gray = preprocess_expiry_image(image_bytes)
    text, confidence = run_tesseract(gray)
    expiry = parse_expiry(text)
    if expiry is None and batch_expiry:
        # fall back to the batch expiry when OCR cannot read a date
        try:
            expiry = date.fromisoformat(batch_expiry[:10])
        except Exception:
            expiry = None
    risk = risk_from_expiry(expiry, warn_days=warn_days, critical_days=critical_days)
    status = "ok" if expiry is not None else "review"
    payload = fixed_cv_json(
        status=status,
        confidence=confidence,
        evidence_image=evidence,
        extracted_text=text,
        expiry_date=expiry.isoformat() if expiry else None,
        risk=risk,
        source_repo=SOURCE_REPO,
        batch_id=batch_id,
        parsed_from_batch=True if (expiry and parse_expiry(text) is None) else False,
        checked_at=datetime.utcnow().isoformat(),
    )
    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    confirmed = bool(expiry is not None and status == "ok")
    set_span_attribute("smartmed.batch_id", batch_id)
    set_span_attribute("ocr.latency_ms", latency_ms)
    set_span_attribute("ocr.confidence", float(confidence))
    set_span_attribute("expiry.confirmed", confirmed)
    record_expiry_confirmed("smartmed-expiry", confirmed=confirmed, batch_id=batch_id)
    logger.info(
        "expiry scan",
        extra={
            "event": "expiry_ocr", "batch_id": batch_id,
            "expiry_date": expiry.isoformat() if expiry else None,
            "expiry_confirmed": confirmed, "confidence": float(confidence),
            "cv_latency_ms": latency_ms, "status": status, "risk": risk,
        },
    )
    return payload


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("EXPIRY_PORT", "8102")))
