"""Structured JSON log formatter with OpenTelemetry trace_id/span_id."""
import json
import logging
from datetime import datetime, timezone

_STANDARD = set(logging.makeLogRecord({}).__dict__.keys()) | {"message", "asctime"}


def _trace_ids():
    try:
        from opentelemetry import trace

        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")
    except Exception:
        pass
    return "", ""


class JsonFormatter(logging.Formatter):
    """One JSON object per log line. Extra log fields are merged at top level."""

    def format(self, record):
        trace_id, span_id = _trace_ids()
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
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
