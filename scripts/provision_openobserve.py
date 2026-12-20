#!/usr/bin/env python3
"""Provision OpenObserve dashboards + alert rules for Smart Medicine System.

Usage:
  O2_URL=http://127.0.0.1:5080 O2_ROOT_USER_EMAIL=... O2_ROOT_USER_PASSWORD=... \
      python3 scripts/provision_openobserve.py

Reads .env from the repo root when env vars are not set. Idempotent by name.
OpenObserve API used:
  GET/POST /api/{org}/dashboards
  GET/POST /api/{org}/alerts/destinations
  GET/POST /api/v2/{org}/alerts
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env():
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


load_env()
BASE = os.getenv("O2_URL", "http://127.0.0.1:5080").rstrip("/")
ORG = os.getenv("O2_ORG", "default")
EMAIL = os.getenv("O2_ROOT_USER_EMAIL", "admin@smartmed.local")
PASSWORD = os.getenv("O2_ROOT_USER_PASSWORD", "")
AUTH = "Basic " + base64.b64encode(f"{EMAIL}:{PASSWORD}".encode()).decode()
HEADERS = {"Authorization": AUTH, "Content-Type": "application/json"}


def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=HEADERS, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        return exc.code, {"error": exc.read().decode()[:500]}


def panel(pid, title, sql, y, panel_type="table"):
    return {
        "id": pid,
        "type": panel_type,
        "title": title,
        "description": "",
        "queryType": "sql",
        "config": {"show_legends": False},
        "layout": {"x": 0, "y": y, "w": 48, "h": 9, "i": y + 1},
        "queries": [
            {
                "query": sql,
                "customQuery": True,
                "fields": {
                    "stream": "default",
                    "stream_type": "logs",
                    "x": [],
                    "y": [],
                    "filter": {"filterType": "group", "logicalOperator": "AND", "conditions": []},
                },
                "config": {"promql_legend": ""},
            }
        ],
    }


DASHBOARDS = [
    {
        "title": "System Health",
        "description": "Requests, latency, errors and service liveness (logs/traces stream default).",
        "tabs": [
            {
                "tabId": "system",
                "name": "System Health",
                "panels": [
                    panel("sh1", "Requests by service and status",
                          'SELECT service_name, status_code, count(*) AS requests FROM "default" '
                          "WHERE event='request' GROUP BY service_name, status_code", 0),
                    panel("sh2", "Request latency (ms) by service",
                          'SELECT service_name, round(avg(request_latency_ms),2) AS avg_ms, '
                          'max(request_latency_ms) AS max_ms FROM "default" '
                          "WHERE request_latency_ms IS NOT NULL GROUP BY service_name", 1),
                    panel("sh3", "Recent errors",
                          'SELECT _timestamp, service_name, logger, message FROM "default" '
                          "WHERE level='ERROR' ORDER BY _timestamp DESC", 2),
                    panel("sh4", "Recent requests",
                          'SELECT _timestamp, service_name, request_method, request_path, '
                          'status_code, request_latency_ms FROM "default" '
                          "WHERE event='request' ORDER BY _timestamp DESC", 3),
                ],
            }
        ],
        "variables": {"list": []},
        "defaultDatetimeDuration": {"type": "relative", "relativeTimePeriod": "15m"},
    },
    {
        "title": "CV Quality",
        "description": "CV frames analyzed, defect rate, confidence and latency.",
        "tabs": [
            {
                "tabId": "cv",
                "name": "CV Quality",
                "panels": [
                    panel("cv1", "Frames analyzed and defects",
                          'SELECT service_name, count(*) AS frames, '
                          'sum(CASE WHEN defect_detected THEN 1 ELSE 0 END) AS defects '
                          'FROM "default" WHERE event=\'cv_quality\' GROUP BY service_name', 0),
                    panel("cv2", "Defect rate (%)",
                          "SELECT CASE WHEN count(*)=0 THEN 0 ELSE round(sum(CASE WHEN "
                          "defect_detected THEN 1 ELSE 0 END)*100.0/count(*),2) END AS defect_rate_pct "
                          "FROM \"default\" WHERE event='cv_quality'", 1),
                    panel("cv3", "Confidence and CV latency",
                          'SELECT service_name, round(avg(confidence),3) AS avg_confidence, '
                          'round(avg(cv_latency_ms),2) AS avg_latency_ms FROM "default" '
                          "WHERE event='cv_quality' GROUP BY service_name", 2),
                    panel("cv4", "Recent CV checks",
                          'SELECT _timestamp, batch_id, category, defect_detected, confidence, '
                          'cv_latency_ms, status FROM "default" WHERE event=\'cv_quality\' '
                          "ORDER BY _timestamp DESC", 3),
                ],
            }
        ],
        "variables": {"list": []},
        "defaultDatetimeDuration": {"type": "relative", "relativeTimePeriod": "1h"},
    },
    {
        "title": "Expiry Alerts",
        "description": "Expiry OCR confirmation and alerts by type/sector.",
        "tabs": [
            {
                "tabId": "expiry",
                "name": "Expiry Alerts",
                "panels": [
                    panel("ex1", "Expiry scans and confirmations",
                          'SELECT service_name, count(*) AS scans, '
                          'sum(CASE WHEN expiry_confirmed THEN 1 ELSE 0 END) AS confirmed '
                          'FROM "default" WHERE event=\'expiry_ocr\' GROUP BY service_name', 0),
                    panel("ex2", "Alerts by type and sector",
                          'SELECT alert_type, sector, severity, count(*) AS alerts FROM "default" '
                          "WHERE event='alert_created' GROUP BY alert_type, sector, severity", 1),
                    panel("ex3", "Recent alerts",
                          'SELECT _timestamp, alert_type, sector, severity, batch_id, message '
                          'FROM "default" WHERE event=\'alert_created\' ORDER BY _timestamp DESC', 2),
                ],
            }
        ],
        "variables": {"list": []},
        "defaultDatetimeDuration": {"type": "relative", "relativeTimePeriod": "24h"},
    },
    {
        "title": "Hardware Telemetry",
        "description": "Temperature/hardware readings, breaches and offline sync queue depth.",
        "tabs": [
            {
                "tabId": "hw",
                "name": "Hardware Telemetry",
                "panels": [
                    panel("hw1", "Readings and breaches by storage unit",
                          'SELECT storage_unit, count(*) AS readings, '
                          'sum(CASE WHEN anomaly THEN 1 ELSE 0 END) AS breaches FROM "default" '
                          "WHERE event='hardware_reading' GROUP BY storage_unit", 0),
                    panel("hw2", "Recent hardware breaches",
                          'SELECT _timestamp, storage_unit, value_c, risk FROM "default" '
                          "WHERE event='hardware_breach' ORDER BY _timestamp DESC", 1),
                    panel("hw3", "Recent hardware readings",
                          'SELECT _timestamp, storage_unit, value_c, anomaly, threshold_breach '
                          'FROM "default" WHERE event=\'hardware_reading\' ORDER BY _timestamp DESC', 2),
                    panel("hw4", "Offline sync flushes",
                          'SELECT _timestamp, flushed, queue_depth FROM "default" '
                          "WHERE event='offline_sync_flush' ORDER BY _timestamp DESC", 3),
                ],
            }
        ],
        "variables": {"list": []},
        "defaultDatetimeDuration": {"type": "relative", "relativeTimePeriod": "1h"},
    },
]

# Alert SQL runs over the logs stream "default". Names use underscores (OpenObserve rule).
ALERTS = [
    {
        "name": "SmartMed_Core_Down",
        "description": "Core service down: no smartmed-core request/telemetry log in the last 5 minutes.",
        "stream_type": "logs",
        "stream_name": "default",
        "query_condition": {
            "type": "sql",
            "sql": "SELECT count(*) AS core_events FROM \"default\" "
                   "WHERE service_name='smartmed-core'",
        },
        "trigger_condition": {
            "frequency": 1, "frequency_type": "minutes", "period": 5,
            "operator": "<", "threshold": 1, "silence": 15, "align_time": False,
            "cron": "", "tolerance_in_secs": None,
        },
    },
    {
        "name": "SmartMed_Service_5xx_Spike",
        "description": "5xx spike: 10 or more 5xx responses from any service in 5 minutes.",
        "stream_type": "logs",
        "stream_name": "default",
        "query_condition": {
            "type": "sql",
            "sql": 'SELECT count(*) AS errors FROM "default" WHERE status_code >= 500',
        },
        "trigger_condition": {
            "frequency": 1, "frequency_type": "minutes", "period": 5,
            "operator": ">=", "threshold": 10, "silence": 15, "align_time": False,
            "cron": "", "tolerance_in_secs": None,
        },
    },
    {
        "name": "SmartMed_CV_Defect_Rate_High",
        "description": "CV defect rate high: 20% or more defective frames in 15 minutes.",
        "stream_type": "logs",
        "stream_name": "default",
        "query_condition": {
            "type": "sql",
            "sql": "SELECT CASE WHEN count(*)=0 THEN 0 ELSE "
                   "sum(CASE WHEN defect_detected THEN 1 ELSE 0 END)*100.0/count(*) END AS defect_rate_pct "
                   "FROM \"default\" WHERE event='cv_quality'",
        },
        "trigger_condition": {
            "frequency": 1, "frequency_type": "minutes", "period": 15,
            "operator": ">=", "threshold": 20, "silence": 30, "align_time": False,
            "cron": "", "tolerance_in_secs": None,
        },
    },
    {
        "name": "SmartMed_Expired_Batch",
        "description": "Expired batch alert created in the last 15 minutes.",
        "stream_type": "logs",
        "stream_name": "default",
        "query_condition": {
            "type": "sql",
            "sql": 'SELECT count(*) AS expired_alerts FROM "default" '
                   "WHERE event='alert_created' AND alert_type='expired'",
        },
        "trigger_condition": {
            "frequency": 1, "frequency_type": "minutes", "period": 15,
            "operator": ">=", "threshold": 1, "silence": 30, "align_time": False,
            "cron": "", "tolerance_in_secs": None,
        },
    },
    {
        "name": "SmartMed_Sensor_Failure_60s",
        "description": "Sensor failure: no hardware reading in the last 60 seconds.",
        "stream_type": "logs",
        "stream_name": "default",
        "query_condition": {
            "type": "sql",
            "sql": 'SELECT count(*) AS readings FROM "default" WHERE event=\'hardware_reading\'',
        },
        "trigger_condition": {
            "frequency": 1, "frequency_type": "minutes", "period": 1,
            "operator": "<", "threshold": 1, "silence": 10, "align_time": False,
            "cron": "", "tolerance_in_secs": None,
        },
    },
]

DESTINATION_NAME = "smartmed_alerts_webhook"
DESTINATION = {
    "name": DESTINATION_NAME,
    "url": os.getenv("O2_ALERT_WEBHOOK_URL", "https://example.com/webhook"),
    "method": "post",
    "type": "http",
    "template": "Default",
    "skip_tls_verify": False,
}


def main():
    # 1) Destination required by alert rules.
    status, data = api("GET", f"/api/{ORG}/alerts/destinations")
    existing = json.dumps(data)
    if DESTINATION_NAME not in existing:
        status, data = api("POST", f"/api/{ORG}/alerts/destinations", DESTINATION)
        print(f"destination {DESTINATION_NAME}: HTTP {status} {data}")
    else:
        print(f"destination {DESTINATION_NAME}: already present")

    # 2) Dashboards (top-level dashboard JSON).
    status, data = api("GET", f"/api/{ORG}/dashboards")
    titles = set()
    for item in data.get("dashboards", []):
        inner = item.get("v8") or item
        if isinstance(inner, dict) and inner.get("title"):
            titles.add(inner["title"])
    for dash in DASHBOARDS:
        if dash["title"] in titles:
            print(f"dashboard '{dash['title']}': already present")
            continue
        status, data = api("POST", f"/api/{ORG}/dashboards", dash)
        print(f"dashboard '{dash['title']}': HTTP {status}")

    # 3) Alert rules.
    status, data = api("GET", f"/api/v2/{ORG}/alerts")
    body = data.get("list") or data.get("data") or [] if isinstance(data, dict) else data
    existing_names = {a.get("name") for a in body if isinstance(a, dict)} if isinstance(body, list) else set()
    for alert in ALERTS:
        if alert["name"] in existing_names:
            print(f"alert '{alert['name']}': already present")
            continue
        payload = dict(alert)
        payload.update(
            {
                "enabled": True,
                "destinations": [DESTINATION_NAME],
                "context_attributes": None,
                "creates_incident": False,
                "is_real_time": False,
                "template": "",
                "tz_offset": 0,
                "query_condition": {
                    **alert["query_condition"],
                    "aggregation": None, "conditions": None, "multi_time_range": None,
                    "promql": None, "promql_condition": None, "search_event_type": None,
                    "vrl_function": None,
                },
            }
        )
        status, data = api("POST", f"/api/v2/{ORG}/alerts", payload)
        print(f"alert '{alert['name']}': HTTP {status} {data if status >= 400 else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
