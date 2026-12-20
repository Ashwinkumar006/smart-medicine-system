from rest_framework import serializers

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


class UserProfileSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = UserProfile
        fields = ["id", "username", "role", "phone"]


class IndustryConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = IndustryConfig
        fields = "__all__"


class StorageUnitSerializer(serializers.ModelSerializer):
    class Meta:
        model = StorageUnit
        fields = "__all__"


class AssetSerializer(serializers.ModelSerializer):
    class Meta:
        model = Asset
        fields = "__all__"


class ConsignmentSerializer(serializers.ModelSerializer):
    received_by_name = serializers.CharField(source="received_by.username", read_only=True, default=None)
    batch_count = serializers.SerializerMethodField()

    class Meta:
        model = Consignment
        fields = "__all__"

    def get_batch_count(self, obj):
        return obj.batches.count()


class BatchSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source="asset.name", read_only=True)
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    storage_unit_name = serializers.CharField(source="storage_unit.name", read_only=True, default=None)
    days_until_expiry = serializers.ReadOnlyField()
    consignment_no = serializers.CharField(source="consignment.consignment_no", read_only=True, default=None)

    class Meta:
        model = Batch
        fields = "__all__"


class SensorReadingSerializer(serializers.ModelSerializer):
    storage_unit_name = serializers.CharField(source="storage_unit.name", read_only=True)

    class Meta:
        model = SensorReading
        fields = "__all__"


class QualityCheckSerializer(serializers.ModelSerializer):
    batch_label = serializers.SerializerMethodField()

    class Meta:
        model = QualityCheck
        fields = "__all__"

    def get_batch_label(self, obj):
        return f"{obj.batch.asset.name} Batch {obj.batch.batch_no}" if obj.batch_id else None


class RiskAssessmentSerializer(serializers.ModelSerializer):
    batch_label = serializers.SerializerMethodField()

    class Meta:
        model = RiskAssessment
        fields = "__all__"

    def get_batch_label(self, obj):
        return f"{obj.batch.asset.name} Batch {obj.batch.batch_no}" if obj.batch_id else None


class AlertSerializer(serializers.ModelSerializer):
    acknowledged_by_name = serializers.CharField(source="acknowledged_by.username", read_only=True, default=None)
    batch_label = serializers.SerializerMethodField()
    alert_type_display = serializers.CharField(source="get_alert_type_display", read_only=True)

    class Meta:
        model = Alert
        fields = "__all__"

    def get_batch_label(self, obj):
        return f"{obj.batch.asset.name} Batch {obj.batch.batch_no}" if obj.batch_id else None


class AuditLogSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True, default=None)

    class Meta:
        model = AuditLog
        fields = "__all__"


class DatasetVersionSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source="created_by.username", read_only=True, default=None)

    class Meta:
        model = DatasetVersion
        fields = "__all__"


class ModelVersionSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source="created_by.username", read_only=True, default=None)
    dataset_name = serializers.CharField(source="dataset.name", read_only=True, default=None)

    class Meta:
        model = ModelVersion
        fields = "__all__"
