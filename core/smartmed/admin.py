from django.contrib import admin

from .models import (
    Alert,
    Asset,
    AuditLog,
    Batch,
    Consignment,
    DatasetVersion,
    IndustryConfig,
    ModelVersion,
    QualityCheck,
    RiskAssessment,
    SensorReading,
    StorageUnit,
    UserProfile,
)

for model in (UserProfile, IndustryConfig, StorageUnit, Asset, Consignment, Batch,
              SensorReading, QualityCheck, RiskAssessment, Alert, AuditLog,
              DatasetVersion, ModelVersion):
    admin.site.register(model)
