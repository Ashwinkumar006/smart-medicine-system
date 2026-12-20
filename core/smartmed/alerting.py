"""LangGraph alert automation: 30-day, 7-day, expired, quality, temperature,
acknowledge, escalation, email + dashboard channels.
"""
import logging
from datetime import timedelta
from pathlib import Path
from typing import TypedDict

import requests

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone
from langgraph.graph import END, START, StateGraph

from . import telemetry
from .models import Alert, Batch, SensorReading, User
from .risk import (
    apply_batch_risk,
    ensure_alert_dedupe,
    get_active_industry,
    log_action,
    rules_for,
)

logger = logging.getLogger("smartmed.alerting")
EMAIL_LOG = Path(settings.LOGS_DIR) / "email.log"


class AlertState(TypedDict, total=False):
    action: str
    alert_id: int
    user_id: int
    created: list
    specs: list
    notified_dashboard: list
    emailed: list
    escalated: list
    acknowledged: list
    errors: list


def _send_email(subject: str, body: str, to=None):
    to = to or settings.ALERT_EMAIL_TO
    line = f"[{timezone.now().isoformat()}] TO={','.join(to)} SUBJECT={subject}\n{body}\n{'-' * 60}\n"
    try:
        EMAIL_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(EMAIL_LOG, "a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception as exc:  # pragma: no cover
        logger.warning("Could not append email log: %s", exc)
    sent = False
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, to, fail_silently=True)
        sent = True
    except Exception as exc:
        logger.warning("Email send failed: %s", exc)
    return sent, line.strip()


def _send_slack(subject: str, body: str) -> (bool, str):
    url = getattr(settings, "SLACK_WEBHOOK_URL", "") or ""
    if not url:
        return False, "slack disabled (no webhook url)"
    payload = {"text": f"*{subject}*\n{body}"}
    channel = getattr(settings, "SLACK_CHANNEL", "") or ""
    if channel:
        payload["channel"] = channel
    try:
        resp = requests.post(url, json=payload, timeout=10)
        ok = 200 <= resp.status_code < 300
        log = f"[{timezone.now().isoformat()}] slack status={resp.status_code} body={resp.text[:200]}"
        if not ok:
            logger.warning("Slack send failed: %s %s", resp.status_code, resp.text[:200])
        return ok, log
    except Exception as exc:
        logger.warning("Slack send failed: %s", exc)
        return False, f"slack error: {exc}"


def _create_linear_issue(subject: str, body: str) -> (bool, str):
    key = getattr(settings, "LINEAR_API_KEY", "") or ""
    team_id = getattr(settings, "LINEAR_TEAM_ID", "") or ""
    if not key or not team_id:
        return False, "linear disabled (no api key/team)"
    mutation = """
    mutation CreateIssue($title: String!, $description: String, $teamId: String!, $projectId: String) {
      issueCreate(input: {title: $title, description: $description, teamId: $teamId, projectId: $projectId}) {
        success
        issue { id url }
      }
    }
    """
    variables = {"title": subject, "description": body, "teamId": team_id}
    project_id = getattr(settings, "LINEAR_PROJECT_ID", "") or ""
    if project_id:
        variables["projectId"] = project_id
    else:
        variables["projectId"] = None
    try:
        resp = requests.post(
            "https://api.linear.app/graphql",
            json={"query": mutation, "variables": variables},
            headers={"Authorization": key, "Content-Type": "application/json"},
            timeout=10,
        )
        ok = 200 <= resp.status_code < 300
        log = f"[{timezone.now().isoformat()}] linear status={resp.status_code} body={resp.text[:200]}"
        if not ok:
            logger.warning("Linear issue create failed: %s %s", resp.status_code, resp.text[:200])
        return ok, log
    except Exception as exc:
        logger.warning("Linear issue create failed: %s", exc)
        return False, f"linear error: {exc}"


def _send_discord(subject: str, body: str) -> (bool, str):
    url = getattr(settings, "DISCORD_WEBHOOK_URL", "") or ""
    if not url:
        return False, "discord disabled (no webhook url)"
    payload = {"content": f"**{subject}**\n{body}"}
    try:
        resp = requests.post(url, json=payload, timeout=10)
        ok = 200 <= resp.status_code < 300
        log = f"[{timezone.now().isoformat()}] discord status={resp.status_code} body={resp.text[:200]}"
        if not ok:
            logger.warning("Discord send failed: %s %s", resp.status_code, resp.text[:200])
        return ok, log
    except Exception as exc:
        logger.warning("Discord send failed: %s", exc)
        return False, f"discord error: {exc}"


def node_evaluate(state: AlertState) -> AlertState:
    """Scan batches and build alert specs (30-day, 7-day, expired, quality, temperature)."""
    industry = get_active_industry()
    rules = rules_for(industry)
    warn = int(rules.get("expiry_warning_days", 30))
    crit = int(rules.get("expiry_critical_days", 7))
    specs = []
    since = timezone.now() - timedelta(hours=24)
    for batch in Batch.objects.select_related("asset", "storage_unit").all():
        risk = apply_batch_risk(batch, industry)
        days = risk["days_to_expiry"]
        name = f"{batch.asset.name} Batch {batch.batch_no}"
        if days < 0:
            specs.append({
                "type": "expired", "batch_id": batch.id, "severity": "critical",
                "message": f"EXPIRED: {name} expired {abs(days)} day(s) ago. Quarantine immediately.",
                "dedupe": ensure_alert_dedupe("expired", batch=batch),
            })
        elif days <= crit:
            specs.append({
                "type": "expiry_7", "batch_id": batch.id, "severity": "high",
                "message": f"CRITICAL: {name} expires in {days} day(s) ({batch.expiry_date}).",
                "dedupe": ensure_alert_dedupe("expiry_7", batch=batch),
            })
        elif days <= warn:
            specs.append({
                "type": "expiry_30", "batch_id": batch.id, "severity": "warning",
                "message": f"EXPIRING SOON: {name} expires in {days} day(s) ({batch.expiry_date}).",
                "dedupe": ensure_alert_dedupe("expiry_30", batch=batch),
            })
        if risk["status"] == "Quality Review Required":
            specs.append({
                "type": "quality", "batch_id": batch.id, "severity": "high",
                "message": f"QUALITY REVIEW REQUIRED: {name}. {'; '.join(risk['reasons'])}",
                "dedupe": ensure_alert_dedupe("quality", batch=batch),
            })
    # Temperature: any anomalous reading in the last 24h not yet alerted (latest reading per unit first)
    seen_temp = set()
    for reading in SensorReading.objects.filter(anomaly=True, timestamp__gte=since).select_related("storage_unit", "batch"):
        batch = reading.batch
        if batch is None and reading.storage_unit_id:
            batch = Batch.objects.filter(storage_unit_id=reading.storage_unit_id).first()
        dedupe = ensure_alert_dedupe("temperature", batch=batch, storage_unit=reading.storage_unit)
        if dedupe in seen_temp:
            continue
        seen_temp.add(dedupe)
        unit = reading.storage_unit
        tmin = unit.temp_min if unit and unit.temp_min is not None else rules.get("temperature_min", 2.0)
        tmax = unit.temp_max if unit and unit.temp_max is not None else rules.get("temperature_max", 8.0)
        unit_label = unit.name if unit else "storage"
        specs.append({
            "type": "temperature", "batch_id": batch.id if batch else None,
            "storage_unit_id": reading.storage_unit_id, "severity": "high",
            "message": f"TEMPERATURE EXCURSION: {unit_label} read {reading.value:g}{reading.unit} "
                       f"(limits {tmin:g}..{tmax:g}).",
            "dedupe": dedupe,
        })
    state["specs"] = specs
    return state


def node_generate(state: AlertState) -> AlertState:
    created = []
    for spec in state.get("specs", []):
        alert, was_created = Alert.objects.get_or_create(
            dedupe_key=spec["dedupe"],
            defaults={
                "batch_id": spec.get("batch_id"),
                "storage_unit_id": spec.get("storage_unit_id"),
                "alert_type": spec["type"],
                "severity": spec.get("severity", "warning"),
                "message": spec["message"],
                "status": "open",
                "channels": ["dashboard"],
            },
        )
        if was_created:
            created.append(alert.id)
            log_action(None, "ALERT_CREATED", "Alert", alert.id, f"{alert.alert_type}: {alert.message[:120]}")
            industry = get_active_industry()
            sector = industry.code if industry else ""
            telemetry.record_alert(alert.alert_type, sector=sector, severity=alert.severity)
            logger.info(
                "Alert created",
                extra={
                    "event": "alert_created", "alert_id": alert.id,
                    "alert_type": alert.alert_type, "sector": sector,
                    "severity": alert.severity, "batch_id": alert.batch_id,
                    "storage_unit_id": alert.storage_unit_id,
                },
            )
            if alert.severity == "critical":
                subject = f"[SmartMed Alert][{alert.severity.upper()}] {alert.get_alert_type_display()}"
                body = f"{alert.message}\n\nAlert ID: {alert.id}\nType: {alert.alert_type}\nStatus: {alert.status}"
                _create_linear_issue(subject, body)
        elif spec["type"] == "temperature" and alert.message != spec["message"]:
            alert.message = spec["message"]
            alert.storage_unit_id = spec.get("storage_unit_id") or alert.storage_unit_id
            alert.save(update_fields=["message", "storage_unit", "updated_at"])
        elif spec["type"] in ("expiry_30", "expiry_7", "expired", "quality") and alert.message != spec["message"]:
            # Keep the existing alert (no duplicate) but refresh its text after an expiry commit.
            alert.message = spec["message"]
            alert.save(update_fields=["message", "updated_at"])
    state["created"] = created
    return state


def node_notify_dashboard(state: AlertState) -> AlertState:
    ids = set(state.get("created", []))
    notified = []
    for alert in Alert.objects.filter(id__in=ids):
        channels = list(alert.channels or [])
        if "dashboard" not in channels:
            channels.append("dashboard")
        if "email" not in channels:
            channels.append("email")
        alert.channels = channels
        alert.notified_dashboard = True
        alert.save(update_fields=["channels", "notified_dashboard", "updated_at"])
        notified.append(alert.id)
    state["notified_dashboard"] = notified
    return state


def node_notify_email(state: AlertState) -> AlertState:
    emitted = []
    alerts = Alert.objects.filter(notified_email=False, status__in=["open", "escalated"])
    for alert in alerts:
        subject = f"[SmartMed Alert][{alert.severity.upper()}] {alert.get_alert_type_display()}"
        body = f"{alert.message}\n\nAlert ID: {alert.id}\nType: {alert.alert_type}\nStatus: {alert.status}"
        ok, log_line = _send_email(subject, body)
        alert.notified_email = True
        alert.email_log = log_line
        channels = list(alert.channels or [])
        if "email" not in channels:
            channels.append("email")
        alert.channels = channels
        alert.save(update_fields=["notified_email", "email_log", "channels", "updated_at"])
        emitted.append(alert.id)
    state["emailed"] = emitted
    return state


def node_notify_slack(state: AlertState) -> AlertState:
    slacked = []
    alerts = Alert.objects.filter(notified_slack=False, status__in=["open", "escalated"])
    for alert in alerts:
        subject = f"[SmartMed Alert][{alert.severity.upper()}] {alert.get_alert_type_display()}"
        body = f"{alert.message}\n\nAlert ID: {alert.id}\nType: {alert.alert_type}\nStatus: {alert.status}"
        ok, log_line = _send_slack(subject, body)
        alert.slack_log = log_line
        channels = list(alert.channels or [])
        if ok:
            alert.notified_slack = True
            if "slack" not in channels:
                channels.append("slack")
        # Leave notified_slack=False when disabled/failed so it retries once a webhook is added.
        alert.channels = channels
        alert.save(update_fields=["notified_slack", "slack_log", "channels", "updated_at"])
        slacked.append(alert.id)
    state["slacked"] = slacked
    return state


def node_notify_discord(state: AlertState) -> AlertState:
    discorded = []
    alerts = Alert.objects.filter(notified_discord=False, status__in=["open", "escalated"])
    for alert in alerts:
        subject = f"[SmartMed Alert][{alert.severity.upper()}] {alert.get_alert_type_display()}"
        body = f"{alert.message}\n\nAlert ID: {alert.id}\nType: {alert.alert_type}\nStatus: {alert.status}"
        ok, log_line = _send_discord(subject, body)
        alert.discord_log = log_line
        channels = list(alert.channels or [])
        if ok:
            alert.notified_discord = True
            if "discord" not in channels:
                channels.append("discord")
        # Leave notified_discord=False when disabled/failed so it retries once a webhook is added.
        alert.channels = channels
        alert.save(update_fields=["notified_discord", "discord_log", "channels", "updated_at"])
        discorded.append(alert.id)
    state["discorded"] = discorded
    return state


def node_escalate(state: AlertState) -> AlertState:
    threshold = timezone.now() - timedelta(minutes=settings.ALERT_ESCALATION_MINUTES)
    escalated = []
    candidates = Alert.objects.filter(
        status="open", created_at__lte=threshold, alert_type__in=["expiry_30", "expiry_7", "expired", "quality", "temperature"]
    )
    for alert in candidates:
        alert.status = "escalated"
        alert.severity = "critical"
        alert.escalation_level = (alert.escalation_level or 0) + 1
        alert.escalated_at = timezone.now()
        alert.save(update_fields=["status", "severity", "escalation_level", "escalated_at", "updated_at"])
        subject = f"[SmartMed ESCALATION][L{alert.escalation_level}] {alert.get_alert_type_display()}"
        body = f"Unacknowledged alert escalated: {alert.message}\nAlert ID: {alert.id}"
        ok, log_line = _send_email(subject, body)
        if getattr(settings, "SLACK_WEBHOOK_URL", ""):
            _send_slack(subject, body)
        if getattr(settings, "DISCORD_WEBHOOK_URL", ""):
            _send_discord(subject, body)
        log_action(None, "ALERT_ESCALATED", "Alert", alert.id, f"level {alert.escalation_level}")
        escalated.append(alert.id)
    state["escalated"] = escalated
    return state


def node_acknowledge(state: AlertState) -> AlertState:
    alert = Alert.objects.filter(pk=state.get("alert_id")).first()
    if not alert:
        state.setdefault("errors", []).append("alert not found")
        return state
    user = User.objects.filter(pk=state.get("user_id")).first()
    alert.status = "acknowledged"
    alert.acknowledged_by = user
    alert.acknowledged_at = timezone.now()
    alert.save(update_fields=["status", "acknowledged_by", "acknowledged_at", "updated_at"])
    subject = f"[SmartMed ACK] Alert {alert.id} acknowledged"
    body = f"Alert {alert.id} ({alert.alert_type}) acknowledged by {user.username if user else 'unknown'}."
    ok, log_line = _send_email(subject, body)
    log_action(user, "ALERT_ACKNOWLEDGED", "Alert", alert.id, alert.message[:200])
    state["acknowledged"] = [alert.id]
    return state


def _entry(state: AlertState) -> str:
    return "acknowledge" if state.get("action") == "acknowledge" else "scan"


def _build_graph():
    graph = StateGraph(AlertState)
    graph.add_node("evaluate", node_evaluate)
    graph.add_node("generate", node_generate)
    graph.add_node("notify_dashboard", node_notify_dashboard)
    graph.add_node("notify_email", node_notify_email)
    graph.add_node("notify_slack", node_notify_slack)
    graph.add_node("notify_discord", node_notify_discord)
    graph.add_node("escalate", node_escalate)
    graph.add_node("acknowledge", node_acknowledge)
    graph.add_conditional_edges(START, _entry, {"scan": "evaluate", "acknowledge": "acknowledge"})
    graph.add_edge("evaluate", "generate")
    graph.add_edge("generate", "notify_dashboard")
    graph.add_edge("notify_dashboard", "notify_email")
    graph.add_edge("notify_email", "notify_slack")
    graph.add_edge("notify_slack", "notify_discord")
    graph.add_edge("notify_discord", "escalate")
    graph.add_edge("escalate", END)
    graph.add_edge("acknowledge", END)
    return graph.compile()


_GRAPH = None


def get_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = _build_graph()
    return _GRAPH


def run_alert_automation():
    """Run the scan -> alert -> dashboard/email -> escalation LangGraph."""
    result = get_graph().invoke({"action": "scan"})
    logger.info(
        "Alert automation: created=%s emailed=%s escalated=%s",
        len(result.get("created", [])), len(result.get("emailed", [])), len(result.get("escalated", [])),
    )
    return {
        "created": result.get("created", []),
        "emailed": result.get("emailed", []),
        "escalated": result.get("escalated", []),
        "dashboard": result.get("notified_dashboard", []),
    }


def acknowledge_alert(alert_id, user_id):
    result = get_graph().invoke({"action": "acknowledge", "alert_id": int(alert_id), "user_id": int(user_id)})
    return result


def force_escalate(alert_id, user=None):
    alert = Alert.objects.get(pk=alert_id)
    alert.status = "escalated"
    alert.severity = "critical"
    alert.escalation_level = (alert.escalation_level or 0) + 1
    alert.escalated_at = timezone.now()
    alert.save(update_fields=["status", "severity", "escalation_level", "escalated_at", "updated_at"])
    esc_subject = f"[SmartMed ESCALATION][L{alert.escalation_level}] {alert.get_alert_type_display()}"
    esc_body = f"Alert {alert.id} escalated manually: {alert.message}"
    ok, log_line = _send_email(esc_subject, esc_body)
    if getattr(settings, "SLACK_WEBHOOK_URL", ""):
        _send_slack(esc_subject, esc_body)
    if getattr(settings, "DISCORD_WEBHOOK_URL", ""):
        _send_discord(esc_subject, esc_body)
    log_action(user, "ALERT_ESCALATED", "Alert", alert.id, "manual escalation")
    return alert
