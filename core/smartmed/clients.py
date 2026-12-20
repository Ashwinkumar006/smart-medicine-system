"""HTTP clients for the FastAPI subsystem wrapper services."""
import requests
from django.conf import settings


class ServiceError(Exception):
    pass


def _post(url, **kwargs):
    try:
        resp = requests.post(url, timeout=settings.SERVICE_TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        raise ServiceError(f"Service unreachable at {url}: {exc}") from exc
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except Exception:
            detail = resp.text
        raise ServiceError(f"Service error {resp.status_code}: {detail}")
    return resp.json()


def _get(url):
    try:
        resp = requests.get(url, timeout=settings.SERVICE_TIMEOUT)
    except requests.RequestException as exc:
        raise ServiceError(f"Service unreachable at {url}: {exc}") from exc
    if resp.status_code >= 400:
        raise ServiceError(f"Service error {resp.status_code}: {resp.text}")
    return resp.json()


def service_health():
    out = {}
    for name, url in (
        ("quality", settings.SERVICE_QUALITY_URL),
        ("expiry", settings.SERVICE_EXPIRY_URL),
        ("temperature", settings.SERVICE_TEMPERATURE_URL),
        ("inventory", settings.SERVICE_INVENTORY_URL),
    ):
        try:
            out[name] = _get(f"{url}/health")
        except Exception as exc:
            out[name] = {"status": "unavailable", "error": str(exc)}
    return out


def call_quality(file_bytes, filename, category="pill", batch_expiry=None, batch_id=None):
    files = {"file": (filename, file_bytes)}
    data = {"category": category}
    if batch_expiry:
        data["batch_expiry"] = str(batch_expiry)
    if batch_id:
        data["batch_id"] = str(batch_id)
    return _post(f"{settings.SERVICE_QUALITY_URL}/api/quality/predict", files=files, data=data)


def call_expiry(file_bytes, filename, batch_expiry=None, batch_id=None, warn_days=30, critical_days=7):
    files = {"file": (filename, file_bytes)}
    data = {"warn_days": str(warn_days), "critical_days": str(critical_days)}
    if batch_expiry:
        data["batch_expiry"] = str(batch_expiry)
    if batch_id:
        data["batch_id"] = str(batch_id)
    return _post(f"{settings.SERVICE_EXPIRY_URL}/api/expiry/scan", files=files, data=data)


def call_temperature(value, unit="C", timestamp=None, min_temp=None, max_temp=None, history=None, storage_unit=None):
    payload = {
        "value": value,
        "unit": unit,
        "timestamp": timestamp,
        "history": history or [],
        "storage_unit": storage_unit,
    }
    if min_temp is not None:
        payload["min_temp"] = min_temp
    if max_temp is not None:
        payload["max_temp"] = max_temp
    return _post(f"{settings.SERVICE_TEMPERATURE_URL}/api/temperature/check", json=payload)


def call_reorder(items):
    return _post(f"{settings.SERVICE_INVENTORY_URL}/api/v1/reorder/recommendations", json={"items": items})


def call_policy(payload):
    return _post(f"{settings.SERVICE_INVENTORY_URL}/api/v1/optimization/inventory-policy", json=payload)
