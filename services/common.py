"""Shared helpers for the FastAPI subsystem wrapper services."""
import os
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED_DIR = Path(os.getenv("SHARED_DIR", str(ROOT / "core" / "var"))).resolve()
EVIDENCE_DIR = Path(os.getenv("EVIDENCE_DIR", str(SHARED_DIR / "evidence"))).resolve()
MODELS_DIR = Path(os.getenv("SHARED_MODELS_DIR", str(SHARED_DIR / "models"))).resolve()
LOG_DIR = Path(os.getenv("LOG_DIR", str(SHARED_DIR / "logs"))).resolve()

for d in (EVIDENCE_DIR, MODELS_DIR, LOG_DIR):
    d.mkdir(parents=True, exist_ok=True)


def save_evidence(image_bytes: bytes, ext: str = ".png") -> str:
    """Persist the evidence image and return a relative URL-safe path."""
    name = f"evidence_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}{ext}"
    (EVIDENCE_DIR / name).write_bytes(image_bytes)
    return f"evidence/{name}"


def fixed_cv_json(
    status: str,
    confidence: float,
    evidence_image: str,
    extracted_text: str = "",
    expiry_date=None,
    risk: str = "Normal",
    source_repo: str = "",
    **extra,
) -> dict:
    """The fixed CV/OCR API JSON contract used by quality and expiry services."""
    payload = {
        "status": status,
        "confidence": round(float(confidence), 4),
        "evidence_image": evidence_image,
        "extracted_text": extracted_text or "",
        "expiry_date": expiry_date,
        "risk": risk,
        "source_repo": source_repo,
    }
    payload.update(extra)
    return payload


def risk_from_expiry(expiry_date, warn_days: int = 30, critical_days: int = 7) -> str:
    from datetime import date

    if expiry_date is None:
        return "Quality Review Required"
    exp = expiry_date if isinstance(expiry_date, date) else date.fromisoformat(str(expiry_date)[:10])
    days = (exp - date.today()).days
    if days < 0:
        return "Expired"
    if days <= critical_days:
        return "Critical"
    if days <= warn_days:
        return "Expiring Soon"
    return "Normal"
