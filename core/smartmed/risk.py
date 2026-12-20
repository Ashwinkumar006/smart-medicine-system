"""Risk engine: Normal, Expiring Soon, Critical, Expired, Quality Review Required."""
from datetime import date, timedelta

from django.utils import timezone

from .models import (
    Alert,
    AuditLog,
    Batch,
    IndustryConfig,
    QualityCheck,
    RiskAssessment,
    SensorReading,
)

DEFAULT_LABELS = {
    "asset": "Asset",
    "consignment": "Consignment",
    "batch": "Batch",
    "storage_unit": "Storage Unit",
    "expiry": "Expiry Date",
}
DEFAULT_RULES = {
    "expiry_warning_days": 30,
    "expiry_critical_days": 7,
    "temperature_min": 2.0,
    "temperature_max": 8.0,
    "temp_excursion_status": "Quality Review Required",
    "risk_labels": {
        "Normal": "Normal",
        "Expiring Soon": "Expiring Soon",
        "Critical": "Critical",
        "Expired": "Expired",
        "Quality Review Required": "Quality Review Required",
    },
}


def get_active_industry():
    ind = IndustryConfig.objects.filter(is_active=True).first()
    if ind is None:
        ind = IndustryConfig.objects.first()
    return ind


def labels_for(industry):
    labels = dict(DEFAULT_LABELS)
    if industry and industry.labels:
        labels.update(industry.labels)
    return labels


def rules_for(industry):
    rules = {**DEFAULT_RULES, "risk_labels": dict(DEFAULT_RULES["risk_labels"])}
    if industry and industry.rules:
        for k, v in industry.rules.items():
            if k == "risk_labels" and isinstance(v, dict):
                rules["risk_labels"].update(v)
            else:
                rules[k] = v
    return rules


def log_action(user, action, model_name, obj_id="", obj_repr="", details="", ip_address=""):
    AuditLog.objects.create(
        user=user if getattr(user, "is_authenticated", False) else None,
        action=action,
        model_name=model_name,
        object_id=str(obj_id or ""),
        object_repr=str(obj_repr or "")[:300],
        details=str(details or ""),
        ip_address=str(ip_address or "")[:64],
    )


def compute_risk(batch: Batch, industry=None):
    """Return dict(status, score, days_to_expiry, reasons) for a batch."""
    industry = industry or get_active_industry()
    rules = rules_for(industry)
    warn_days = int(rules.get("expiry_warning_days", 30))
    crit_days = int(rules.get("expiry_critical_days", 7))
    now = timezone.now()
    reasons = []

    days = (batch.expiry_date - date.today()).days

    # Quality review signals
    quality_issue = batch.quality_status in ("flagged", "review")
    latest_checks = batch.quality_checks.order_by("-created_at")[:5]
    for chk in latest_checks:
        if chk.check_type == "quality" and chk.status in ("defect", "review"):
            quality_issue = True
            reasons.append(f"CV quality check flagged: {chk.details.get('defect_type', chk.status)} (conf {chk.confidence})")
        if chk.check_type == "expiry" and chk.status == "review":
            quality_issue = True
            reasons.append("Expiry OCR could not confirm a date; manual review needed")
    if batch.quality_status in ("flagged", "review"):
        reasons.append(f"Batch quality status is {batch.quality_status}")

    # Temperature excursion signals (latest reading on linked unit or batch in last 24h)
    temp_anomaly = False
    since = now - timedelta(hours=24)
    readings = SensorReading.objects.filter(anomaly=True, timestamp__gte=since).select_related("storage_unit")
    for r in readings:
        if r.batch_id == batch.id or (batch.storage_unit_id and r.storage_unit_id == batch.storage_unit_id):
            temp_anomaly = True
            unit = r.storage_unit
            tmin = unit.temp_min if unit and unit.temp_min is not None else rules.get("temperature_min")
            tmax = unit.temp_max if unit and unit.temp_max is not None else rules.get("temperature_max")
            reasons.append(f"Temperature anomaly: {r.value:g}{r.unit} at {r.timestamp.isoformat()} (limit {tmin:g}..{tmax:g})")
            break

    if days < 0:
        status = "Expired"
        reasons.append(f"Expired {abs(days)} day(s) ago")
        score = 100.0
    elif quality_issue or temp_anomaly:
        status = rules.get("temp_excursion_status", "Quality Review Required") if (temp_anomaly and not quality_issue) else "Quality Review Required"
        if status not in ("Normal", "Expiring Soon", "Critical", "Expired", "Quality Review Required"):
            status = "Quality Review Required"
        score = 85.0 if status == "Quality Review Required" else 80.0
        if days <= crit_days:
            reasons.append(f"Also expiring in {days} day(s)")
    elif days <= crit_days:
        status = "Critical"
        score = 75.0
        reasons.append(f"Expires in {days} day(s) (<= {crit_days} day critical threshold)")
    elif days <= warn_days:
        status = "Expiring Soon"
        score = 45.0
        reasons.append(f"Expires in {days} day(s) (<= {warn_days} day warning threshold)")
    else:
        status = "Normal"
        score = 5.0
    return {"status": status, "score": score, "days_to_expiry": days, "reasons": reasons}


def apply_batch_risk(batch: Batch, industry=None, save=True, create_assessment=True):
    result = compute_risk(batch, industry)
    if save:
        batch.risk_status = result["status"]
        batch.risk_reason = "; ".join(result["reasons"])
        batch.save(update_fields=["risk_status", "risk_reason", "updated_at"])
    if create_assessment:
        RiskAssessment.objects.filter(batch=batch, is_current=True).update(is_current=False)
        RiskAssessment.objects.create(
            batch=batch,
            status=result["status"],
            days_to_expiry=result["days_to_expiry"],
            score=result["score"],
            reasons=result["reasons"],
        )
    return result


def recompute_all(industry=None):
    results = []
    for batch in Batch.objects.select_related("asset", "storage_unit").all():
        results.append((batch, apply_batch_risk(batch, industry)))
    return results


def ensure_alert_dedupe(alert_type, batch=None, storage_unit=None, suffix=""):
    parts = [alert_type]
    if batch is not None:
        parts.append(f"b{batch.id}")
    if storage_unit is not None:
        parts.append(f"s{storage_unit.id}")
    if suffix:
        parts.append(str(suffix))
    return ":".join(parts)


def open_alert_count(batch):
    return Alert.objects.filter(batch=batch, status__in=["open", "escalated"]).count()
