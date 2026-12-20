"""OpenTelemetry setup for FastAPI subsystem services -> OpenObserve (OTLP HTTP).

Export failures never block requests: exporters run asynchronously with short
timeouts, and all setup is guarded. Logs are structured JSON with trace_id.
"""
import base64
import json
import logging
import os
import time
from datetime import datetime, timezone

try:
    from opentelemetry import metrics, trace
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.logging.handler import LoggingHandler
    from opentelemetry.sdk.logs import LoggerProvider
    from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    _OTEL_AVAILABLE = True
except Exception:  # pragma: no cover
    _OTEL_AVAILABLE = False

logger = logging.getLogger("service.telemetry")
_INITIALIZED = set()
_TRACERS = {}
_METRICS = {}
_STANDARD = set(logging.makeLogRecord({}).__dict__.keys()) | {"message", "asctime"}


def _trace_ids():
    if not _OTEL_AVAILABLE:
        return "", ""
    try:
        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")
    except Exception:
        pass
    return "", ""


class JsonFormatter(logging.Formatter):
    def __init__(self, service_name):
        super().__init__()
        self.service_name = service_name

    def format(self, record):
        trace_id, span_id = _trace_ids()
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "service": self.service_name,
            "message": record.getMessage(),
            "trace_id": trace_id,
            "span_id": span_id,
        }
        for key, value in record.__dict__.items():
            if key in _STANDARD or key.startswith("_") or key in entry:
                continue
            if isinstance(value, (str, int, float, bool, list, dict, type(None))):
                entry[key] = value
            else:
                entry[key] = str(value)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def configure_logging(service_name, log_file):
    formatter = JsonFormatter(service_name)
    handlers = [logging.StreamHandler(), logging.FileHandler(log_file)]
    for handler in handlers:
        handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers = handlers
    root.setLevel(logging.INFO)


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


def setup_telemetry(service_name, service_version="1.0.0"):
    if service_name in _INITIALIZED:
        return
    _INITIALIZED.add(service_name)
    if os.getenv("OBSERVABILITY_ENABLED", "1") == "0":
        return
    if not _OTEL_AVAILABLE:
        logging.getLogger(service_name).warning(
            "OpenTelemetry packages are not installed; telemetry disabled"
        )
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
        _TRACERS[service_name] = trace.get_tracer(service_name)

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
        _METRICS[service_name] = {
            "requests": meter.create_counter("smartmed_requests_total", unit="1"),
            "request_latency": meter.create_histogram(
                "smartmed_request_duration_ms", unit="ms"
            ),
            "cv_frames": meter.create_counter(
                "smartmed_cv_frames_analyzed_total", unit="1"
            ),
            "cv_defects": meter.create_counter(
                "smartmed_cv_defect_frames_total", unit="1"
            ),
            "expiry_confirmed": meter.create_counter(
                "smartmed_expiry_confirmed_total", unit="1"
            ),
            "hardware_readings": meter.create_counter(
                "smartmed_hardware_readings_total", unit="1"
            ),
            "hardware_breaches": meter.create_counter(
                "smartmed_hardware_breaches_total", unit="1"
            ),
        }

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
        logging.getLogger(service_name).info(
            "OpenTelemetry configured",
            extra={
                "event": "telemetry_setup",
                "service_name": service_name,
                "environment": os.getenv("APP_ENV", "production"),
                "otlp_endpoint": endpoint,
            },
        )
    except Exception as exc:
        logger.warning("OpenTelemetry setup failed, continuing without export: %s", exc)


def start_span(service_name, name, attributes=None):
    if not _OTEL_AVAILABLE:
        return _NoopSpan()
    try:
        tracer = _TRACERS.get(service_name) or trace.get_tracer(service_name)
        return tracer.start_as_current_span(name, attributes=attributes or {})
    except Exception:
        return _NoopSpan()


class _NoopSpan:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def set_attribute(self, *args, **kwargs):
        pass


def set_attribute(key, value):
    if not _OTEL_AVAILABLE:
        return
    try:
        span = trace.get_current_span()
        if span is not None and span.is_recording():
            span.set_attribute(key, "" if value is None else value)
    except Exception:
        pass


def _record(service_name, counter, amount, attrs):
    try:
        instruments = _METRICS.get(service_name)
        if instruments:
            instruments[counter].add(amount, attrs)
    except Exception:
        pass


def record_cv_frame(service_name="smartmed-quality", defect=False, batch_id=None):
    attrs = {"service.name": service_name, "batch_id": str(batch_id or "")}
    _record(service_name, "cv_frames", 1, attrs)
    if defect:
        _record(service_name, "cv_defects", 1, attrs)


def record_expiry_confirmed(service_name="smartmed-expiry", confirmed=True, batch_id=None):
    if confirmed:
        _record(service_name, "expiry_confirmed", 1,
                {"service.name": service_name, "batch_id": str(batch_id or "")})


def record_hardware_reading(service_name="smartmed-temperature", breach=False, unit=""):
    attrs = {"service.name": service_name, "storage_unit": str(unit or "")}
    _record(service_name, "hardware_readings", 1, attrs)
    if breach:
        _record(service_name, "hardware_breaches", 1, attrs)


def setup_fastapi_telemetry(app, service_name):
    """Set up OTLP export, FastAPI instrumentation and request logging middleware."""
    setup_telemetry(service_name)
    if _OTEL_AVAILABLE:
        try:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

            FastAPIInstrumentor.instrument_app(app)
        except Exception as exc:
            logging.getLogger(service_name).info("FastAPI instrumentation skipped: %s", exc)

    @app.middleware("http")
    async def smartmed_request_telemetry(request, call_next):
        start = time.perf_counter()
        status_code = 500
        with start_span(
            service_name,
            f"{request.method} {request.url.path}",
            {
                "http.method": request.method,
                "http.target": request.url.path,
                "service.name": service_name,
            },
        ) as span:
            try:
                response = await call_next(request)
                status_code = response.status_code
                try:
                    span.set_attribute("http.status_code", status_code)
                except Exception:
                    pass
                return response
            finally:
                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                try:
                    instruments = _METRICS.get(service_name)
                    if instruments:
                        attrs = {
                            "http.method": request.method,
                            "http.route": request.url.path,
                            "http.status_code": int(status_code),
                        }
                        instruments["requests"].add(1, attrs)
                        instruments["request_latency"].record(latency_ms, attrs)
                except Exception:
                    pass
                logging.getLogger(service_name).info(
                    "request",
                    extra={
                        "event": "request",
                        "request_method": request.method,
                        "request_path": request.url.path,
                        "status_code": status_code,
                        "request_latency_ms": latency_ms,
                    },
                )
