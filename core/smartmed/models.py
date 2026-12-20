"""Generic, industry-configurable models for the integrated system.

Field patterns reuse pharmacentral_project (Drug.days_until_expiry / status,
AuditLog) and AI-Pharmacy-Management-System (batch/FEFO inventory schema).
"""
from datetime import date

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


class UserProfile(models.Model):
    ROLE_CHOICES = [
        ("admin", "Admin"),
        ("store_manager", "Store Manager"),
        ("viewer", "Viewer"),
    ]
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="viewer")
    phone = models.CharField(max_length=30, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"


class IndustryConfig(models.Model):
    """Changes labels and rules; core code stays the same across industries."""
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=40, unique=True)
    description = models.TextField(blank=True)
    labels = models.JSONField(default=dict, blank=True)
    rules = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_active:
            IndustryConfig.objects.exclude(pk=self.pk).update(is_active=False)

    def __str__(self):
        return f"{self.name} ({self.code})"


class StorageUnit(models.Model):
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=40, unique=True)
    industry = models.ForeignKey(IndustryConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="storage_units")
    storage_type = models.CharField(max_length=60, default="ambient")
    location = models.CharField(max_length=200, blank=True)
    temp_min = models.FloatField(default=2.0)
    temp_max = models.FloatField(default=8.0)
    capacity = models.PositiveIntegerField(default=1000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.code})"


class Asset(models.Model):
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=60, unique=True)
    asset_type = models.CharField(max_length=80, default="medicine")
    category = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    unit = models.CharField(max_length=30, default="units")
    industry = models.ForeignKey(IndustryConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="assets")
    min_stock = models.PositiveIntegerField(default=20)
    unit_cost = models.FloatField(default=0.0)
    lead_time_days = models.PositiveIntegerField(default=7)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} [{self.code}]"


class Consignment(models.Model):
    STATUS_CHOICES = [
        ("received", "Received"),
        ("split", "Batch Split"),
        ("allocated", "Allocated"),
        ("stored", "Stored"),
    ]
    consignment_no = models.CharField(max_length=60, unique=True)
    supplier = models.CharField(max_length=200)
    invoice_no = models.CharField(max_length=100, blank=True)
    received_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    industry = models.ForeignKey(IndustryConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="consignments")
    received_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="received")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at"]

    def __str__(self):
        return f"{self.consignment_no} - {self.supplier}"


class Batch(models.Model):
    QUALITY_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("pass", "Passed"),
        ("flagged", "Flagged"),
        ("review", "Review"),
    ]
    consignment = models.ForeignKey(Consignment, null=True, blank=True, on_delete=models.SET_NULL, related_name="batches")
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="batches")
    storage_unit = models.ForeignKey(StorageUnit, null=True, blank=True, on_delete=models.SET_NULL, related_name="batches")
    batch_no = models.CharField(max_length=80, db_index=True)
    quantity = models.PositiveIntegerField(default=0)
    unit = models.CharField(max_length=30, default="units")
    mfg_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(db_index=True)
    purchase_cost = models.FloatField(default=0.0)
    quality_status = models.CharField(max_length=20, choices=QUALITY_STATUS_CHOICES, default="pending")
    quality_notes = models.TextField(blank=True)
    risk_status = models.CharField(max_length=40, default="Normal", db_index=True)
    risk_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["expiry_date"]
        indexes = [models.Index(fields=["asset", "batch_no"])]

    @property
    def days_until_expiry(self):
        return (self.expiry_date - date.today()).days

    def __str__(self):
        return f"{self.asset.name} Batch {self.batch_no}"


class SensorReading(models.Model):
    storage_unit = models.ForeignKey(StorageUnit, on_delete=models.CASCADE, related_name="sensor_readings")
    batch = models.ForeignKey(Batch, null=True, blank=True, on_delete=models.SET_NULL, related_name="sensor_readings")
    value = models.FloatField()
    unit = models.CharField(max_length=10, default="C")
    timestamp = models.DateTimeField(default=timezone.now)
    source = models.CharField(max_length=80, default="manual")
    anomaly = models.BooleanField(default=False)
    risk = models.CharField(max_length=40, default="Normal")
    raw_response = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-timestamp"]


class QualityCheck(models.Model):
    CHECK_TYPES = [
        ("quality", "CV Quality"),
        ("expiry", "Expiry OCR/CV"),
        ("temperature", "Temperature"),
    ]
    batch = models.ForeignKey(Batch, on_delete=models.CASCADE, related_name="quality_checks")
    check_type = models.CharField(max_length=20, choices=CHECK_TYPES)
    status = models.CharField(max_length=30, default="pending")
    confidence = models.FloatField(default=0.0)
    evidence_image = models.CharField(max_length=255, blank=True)
    extracted_text = models.TextField(blank=True)
    extracted_expiry = models.DateField(null=True, blank=True)
    risk = models.CharField(max_length=40, default="Normal")
    source_repo = models.CharField(max_length=200, blank=True)
    details = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class RiskAssessment(models.Model):
    batch = models.ForeignKey(Batch, on_delete=models.CASCADE, related_name="risk_assessments")
    status = models.CharField(max_length=40)
    days_to_expiry = models.IntegerField(null=True, blank=True)
    score = models.FloatField(default=0.0)
    reasons = models.JSONField(default=list, blank=True)
    is_current = models.BooleanField(default=True)
    computed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-computed_at"]


class Alert(models.Model):
    ALERT_TYPES = [
        ("expiry_30", "Expiry 30-day"),
        ("expiry_7", "Expiry 7-day"),
        ("expired", "Expired"),
        ("quality", "Quality Review"),
        ("temperature", "Temperature Excursion"),
        ("escalation", "Escalation"),
    ]
    STATUS_CHOICES = [
        ("open", "Open"),
        ("acknowledged", "Acknowledged"),
        ("escalated", "Escalated"),
        ("resolved", "Resolved"),
    ]
    batch = models.ForeignKey(Batch, null=True, blank=True, on_delete=models.SET_NULL, related_name="alerts")
    storage_unit = models.ForeignKey(StorageUnit, null=True, blank=True, on_delete=models.SET_NULL, related_name="alerts")
    alert_type = models.CharField(max_length=30, choices=ALERT_TYPES)
    severity = models.CharField(max_length=20, default="warning")
    message = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open", db_index=True)
    channels = models.JSONField(default=list, blank=True)
    notified_dashboard = models.BooleanField(default=False)
    notified_email = models.BooleanField(default=False)
    notified_slack = models.BooleanField(default=False)
    notified_discord = models.BooleanField(default=False)
    email_log = models.TextField(blank=True)
    slack_log = models.TextField(blank=True)
    discord_log = models.TextField(blank=True)
    acknowledged_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="ack_alerts")
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    escalated_at = models.DateTimeField(null=True, blank=True)
    escalation_level = models.IntegerField(default=0)
    dedupe_key = models.CharField(max_length=160, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]


class AuditLog(models.Model):
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=40)
    model_name = models.CharField(max_length=80)
    object_id = models.CharField(max_length=60, blank=True)
    object_repr = models.CharField(max_length=300, blank=True)
    details = models.TextField(blank=True)
    ip_address = models.CharField(max_length=64, blank=True, default="")
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp"]


class LoginAttempt(models.Model):
    """Per username+IP failed-login counter for 15 minute lockout."""
    username = models.CharField(max_length=150, db_index=True)
    ip_address = models.CharField(max_length=64, default="unknown")
    failed_count = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True, db_index=True)
    last_failed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("username", "ip_address")]


class DatasetVersion(models.Model):
    KIND_CHOICES = [("quality", "Quality CV"), ("temperature", "Temperature")]
    name = models.CharField(max_length=160)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default="quality")
    version = models.CharField(max_length=40)
    file = models.CharField(max_length=255)
    rows = models.IntegerField(default=0)
    checksum = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=30, default="uploaded")
    metrics = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class ModelVersion(models.Model):
    KIND_CHOICES = [("quality", "Quality CV"), ("temperature", "Temperature")]
    STATUS_CHOICES = [
        ("trained", "Trained"),
        ("evaluated", "Evaluated"),
        ("active", "Active"),
        ("archived", "Archived"),
    ]
    name = models.CharField(max_length=160)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default="quality")
    version = models.CharField(max_length=40)
    algorithm = models.CharField(max_length=120, default="RandomForestClassifier")
    dataset = models.ForeignKey(DatasetVersion, null=True, blank=True, on_delete=models.SET_NULL, related_name="models")
    artifact = models.CharField(max_length=255, blank=True)
    metrics = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="trained")
    is_active = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    activated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.kind}:{self.name}:{self.version}"


class LiveQualityEpisode(models.Model):
    """Tracks one continuous live-camera defect episode per batch and stream."""
    batch = models.ForeignKey(Batch, on_delete=models.CASCADE, related_name="live_quality_episodes")
    stream_id = models.CharField(max_length=80, default="default")
    defect_active = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = (("batch", "stream_id"),)

    def __str__(self):
        return f"Batch {self.batch_id} stream {self.stream_id} defect={self.defect_active}"
