"""OpenTelemetry setup for Django core -> OpenObserve (OTLP HTTP).

Failure of the observability backend must never block a request: exporters run
in background processors with a short timeout and every setup step is guarded.
"""
import base64
import logging
import os
import time

try:  # OpenTelemetry is optional at runtime so local dev still boots.
    from opentelemetry import metrics, trace
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.logging.handler import LoggingHandler
    from opentelemetry.metrics import Observation
    from opentelemetry.sdk.logs import LoggerProvider
    from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    _OTEL_AVAILABLE = True
except Exception:  # pragma: no cover - optional dependency
    _OTEL_AVAILABLE = False

logger = logging.getLogger("smartmed.telemetry")
_INITIALIZED = False
_TRACER = None
_METRICS = {}
_QUEUE_DEPTH = 0


def _otlp_headers():
    raw = os.getenv("OTEL_EXPORTER_OTLP_HEADERS", "").strip()
    if raw:
        headers = {}
        for part in raw.split(","):
            if "=" in part:
                key, value = part.split("=", 1)
                headers[key.strip()] = value.strip().replace("%20", " ")
        if headers:
            return headers
    email = os.getenv("O2_ROOT_USER_EMAIL", "")
    password = os.getenv("O2_ROOT_USER_PASSWORD", "")
    if email and password:
        token = base64.b64encode(f"{email}:{password}".encode()).decode()
        return {"Authorization": f"Basic {token}"}
    return {}


def setup_telemetry(service_name="smartmed-core", service_version="1.0.0"):
    """Configure traces, metrics, logs and Django/requests instrumentation once."""
    global _INITIALIZED, _TRACER
    if _INITIALIZED:
        return
    _INITIALIZED = True
    if os.getenv("OBSERVABILITY_ENABLED", "1") == "0":
        return
    if not _OTEL_AVAILABLE:
        logger.warning("OpenTelemetry packages are not installed; telemetry disabled")
        return
    try:
        endpoint = os.getenv(
            "OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:5080/api/default"
        ).rstrip("/")
        timeout_ms = int(os.getenv("OTEL_EXPORTER_OTLP_TIMEOUT_MS", "2000"))
        timeout_s = max(0.2, timeout_ms / 1000.0)
        headers = _otlp_headers()
        resource = Resource.create(
            {
                "service.name": service_name,
                "service.version": service_version,
                "deployment.environment": os.getenv("APP_ENV", "production"),
            }
        )

        tracer_provider = TracerProvider(resource=resource)
        tracer_provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(
                    endpoint=f"{endpoint}/v1/traces", headers=headers, timeout=timeout_s
                ),
                schedule_delay_millis=2000,
                export_timeout_millis=timeout_ms,
                max_queue_size=2048,
                max_export_batch_size=128,
            )
        )
        trace.set_tracer_provider(tracer_provider)
        _TRACER = trace.get_tracer(service_name)

        meter_provider = MeterProvider(
            resource=resource,
            metric_readers=[
                PeriodicExportingMetricReader(
                    OTLPMetricExporter(
                        endpoint=f"{endpoint}/v1/metrics", headers=headers, timeout=timeout_s
                    ),
                    export_interval_millis=15000,
                    export_timeout_millis=timeout_ms,
                )
            ],
        )
        metrics.set_meter_provider(meter_provider)
        meter = metrics.get_meter(service_name)
        _METRICS["requests"] = meter.create_counter("smartmed_requests_total", unit="1")
        _METRICS["request_latency"] = meter.create_histogram(
            "smartmed_request_duration_ms", unit="ms"
        )
        _METRICS["cv_frames"] = meter.create_counter(
            "smartmed_cv_frames_analyzed_total", unit="1"
        )
        _METRICS["cv_defects"] = meter.create_counter(
            "smartmed_cv_defect_frames_total", unit="1"
        )
        _METRICS["expiry_confirmed"] = meter.create_counter(
            "smartmed_expiry_confirmed_total", unit="1"
        )
        _METRICS["alerts"] = meter.create_counter("smartmed_alerts_created_total", unit="1")
        _METRICS["hardware_readings"] = meter.create_counter(
            "smartmed_hardware_readings_total", unit="1"
        )
        _METRICS["hardware_breaches"] = meter.create_counter(
            "smartmed_hardware_breaches_total", unit="1"
        )
        meter.create_observable_gauge(
            "smartmed_queue_depth",
            callbacks=[lambda options: [Observation(_QUEUE_DEPTH)]],
            unit="1",
            description="Pending offline sync queue depth",
        )

        logger_provider = LoggerProvider(resource=resource)
        logger_provider.add_log_record_processor(
            BatchLogRecordProcessor(
                OTLPLogExporter(
                    endpoint=f"{endpoint}/v1/logs", headers=headers, timeout=timeout_s
                ),
                schedule_delay_millis=2000,
                export_timeout_millis=timeout_ms,
                max_queue_size=4096,
            )
        )
        set_logger_provider(logger_provider)
        root = logging.getLogger()
        handler = LoggingHandler(level=logging.INFO, logger_provider=logger_provider)
        handler._smartmed_handler = True
        if not any(getattr(h, "_smartmed_handler", False) for h in root.handlers):
            root.addHandler(handler)

        # Django + outbound HTTP instrumentation (best-effort).
        try:
            from opentelemetry.instrumentation.django import DjangoInstrumentor

            DjangoInstrumentor().instrument()
        except Exception as exc:
            logger.info("Django instrumentation skipped: %s", exc)
        try:
            from opentelemetry.instrumentation.requests import RequestsInstrumentor

            RequestsInstrumentor().instrument()
        except Exception as exc:
            logger.info("Requests instrumentation skipped: %s", exc)
        try:
            from opentelemetry.instrumentation.logging import LoggingInstrumentor

            LoggingInstrumentor().instrument(set_logging_format=False)
        except Exception as exc:
            logger.info("Logging instrumentation skipped: %s", exc)
        logger.info(
            "OpenTelemetry configured",
            extra={
                "event": "telemetry_setup",
                "service_name": service_name,
                "environment": os.getenv("APP_ENV", "production"),
                "otlp_endpoint": endpoint,
            },
        )
    except Exception as exc:  # never block app startup
        logger.warning("OpenTelemetry setup failed, continuing without export: %s", exc)


def get_tracer():
    if _TRACER is not None:
        return _TRACER
    if _OTEL_AVAILABLE:
        try:
            return trace.get_tracer("smartmed-core")
        except Exception:
            pass
    return None


class _NoopSpan:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def set_attribute(self, *args, **kwargs):
        pass


def start_span(name, attributes=None):
    tracer = get_tracer()
    if tracer is None:
        return _NoopSpan()
    try:
        return tracer.start_as_current_span(name, attributes=attributes or {})
    except Exception:
        return _NoopSpan()


def set_attribute(key, value):
    if not _OTEL_AVAILABLE:
        return
    try:
        current = trace.get_current_span()
        if current is not None and current.is_recording():
            current.set_attribute(key, "" if value is None else value)
    except Exception:
        pass


def current_trace_id():
    if not _OTEL_AVAILABLE:
        return ""
    try:
        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            return format(ctx.trace_id, "032x")
    except Exception:
        pass
    return ""


def record_request(method, path, status, latency_ms, route=""):
    counters = _METRICS
    if not counters:
        return
    try:
        attrs = {"http.method": method, "http.route": route or path, "http.status_code": int(status)}
        counters["requests"].add(1, attrs)
        counters["request_latency"].record(latency_ms, attrs)
    except Exception:
        pass


def record_cv_frame(defect=False, service="smartmed-quality"):
    if not _METRICS:
        return
    try:
        _METRICS["cv_frames"].add(1, {"service.name": service})
        if defect:
            _METRICS["cv_defects"].add(1, {"service.name": service})
    except Exception:
        pass


def record_expiry_confirmed(confirmed=True, service="smartmed-expiry"):
    if not _METRICS:
        return
    try:
        if confirmed:
            _METRICS["expiry_confirmed"].add(1, {"service.name": service})
    except Exception:
        pass


def record_alert(alert_type, sector="", severity="warning"):
    if not _METRICS:
        return
    try:
        _METRICS["alerts"].add(
            1, {"alert_type": alert_type or "unknown", "sector": sector or "unknown",
                "severity": severity or "warning"}
        )
    except Exception:
        pass


def record_hardware_reading(breach=False, sector="", unit=""):
    if not _METRICS:
        return
    try:
        attrs = {"sector": sector or "unknown", "storage_unit": unit or "unknown"}
        _METRICS["hardware_readings"].add(1, attrs)
        if breach:
            _METRICS["hardware_breaches"].add(1, attrs)
    except Exception:
        pass


def set_queue_depth(depth):
    global _QUEUE_DEPTH
    try:
        _QUEUE_DEPTH = max(0, int(depth))
    except Exception:
        pass


class RequestTelemetryMiddleware:
    """Guaranteed request span + structured latency/status log for every request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.perf_counter()
        path = request.path
        method = getattr(request, "method", "GET")
        status = 500
        try:
            with start_span(
                f"{method} {path}",
                {
                    "http.method": method,
                    "http.target": path,
                    "http.route": path,
                    "service.name": "smartmed-core",
                },
            ) as span:
                response = self.get_response(request)
                status = getattr(response, "status_code", 200)
                try:
                    span.set_attribute("http.status_code", status)
                except Exception:
                    pass
                return response
        except Exception:
            status = 500
            raise
        finally:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            record_request(method, path, status, latency_ms)
            user_id = None
            try:
                if getattr(request, "user", None) and request.user.is_authenticated:
                    user_id = request.user.id
            except Exception:
                pass
            try:
                logger.info(
                    "request",
                    extra={
                        "event": "request",
                        "request_method": method,
                        "request_path": path,
                        "status_code": status,
                        "request_latency_ms": latency_ms,
                        "user_id": user_id,
                    },
                )
            except Exception:
                pass
