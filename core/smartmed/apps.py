from django.apps import AppConfig


class SmartmedConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "smartmed"
    verbose_name = "Smart Medicine System"

    def ready(self):
        try:
            from .telemetry import setup_telemetry

            setup_telemetry("smartmed-core")
        except Exception:  # observability must never block startup
            pass
