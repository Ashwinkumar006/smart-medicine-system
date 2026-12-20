from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register(r"industries", views.IndustryViewSet)
router.register(r"storage-units", views.StorageUnitViewSet)
router.register(r"assets", views.AssetViewSet)
router.register(r"consignments", views.ConsignmentViewSet)
router.register(r"batches", views.BatchViewSet)
router.register(r"sensors", views.SensorReadingViewSet)
router.register(r"quality-checks", views.QualityCheckViewSet)
router.register(r"risks", views.RiskAssessmentViewSet)
router.register(r"alerts", views.AlertViewSet)
router.register(r"audit-logs", views.AuditLogViewSet)
router.register(r"datasets", views.DatasetVersionViewSet)
router.register(r"models", views.ModelVersionViewSet)

urlpatterns = [
    path("health/", views.health_view),
    path("auth/login/", views.login_view),
    path("auth/logout/", views.logout_view),
    path("auth/me/", views.me_view),
    path("auth/change-password/", views.change_password_view),
    path("users/", views.users_view),
    path("users/<int:pk>/deactivate/", views.deactivate_user_view),
    path("users/<int:pk>/activate/", views.activate_user_view),
    path("users/<int:pk>/role/", views.user_role_view),
    path("offline-sync/", views.offline_sync_view),
    path("config/active/", views.active_config),
    path("industries/<int:pk>/activate/", views.activate_industry),
    path("consignments/receive/", views.receive_consignment),
    path("consignments/<int:pk>/split/", views.split_consignment),
    path("consignments/<int:pk>/allocate/", views.allocate_consignment),
    path("batches/<int:pk>/split/", views.split_batch),
    path("batches/<int:pk>/allocate/", views.allocate_batch),
    path("batches/<int:pk>/quality-check/", views.quality_check_upload),
    path("batches/<int:pk>/expiry-scan/", views.expiry_scan_upload),
    path("live/quality/", views.live_quality_frame),
    path("live/expiry/", views.live_expiry_frame),
    path("live/expiry/commit/", views.live_expiry_commit),
    path("batches/<int:pk>/risk/", views.batch_risk_view),
    path("sensors/reading/", views.sensor_reading_create),
    path("alerts/run/", views.run_alerts_view),
    path("alerts/<int:pk>/acknowledge/", views.acknowledge_alert),
    path("alerts/<int:pk>/escalate/", views.escalate_alert),
    path("dashboard/", views.dashboard_view),
    path("services/health/", views.service_health_view),
    path("monitoring/stream/", views.monitoring_stream),
    path("retrain/datasets/", views.upload_dataset_view),
    path("retrain/datasets/<int:pk>/train/", views.train_dataset_view),
    path("models/<int:pk>/run/", views.run_model_view),
    path("models/<int:pk>/activate/", views.activate_model_view),
    path("reports/expiry/", views.expiry_report_view),
    path("reports/inventory/", views.inventory_report_view),
    path("replenishment/", views.replenishment_view),
    path("", include(router.urls)),
]
