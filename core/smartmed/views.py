"""REST API + PWA shell for the Smart Medicine Storage, Quality Monitoring &
Expiry Alerting System. Generic models + IndustryConfig drive all industries."""
import json
import logging
import mimetypes
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import render
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework import status as http_status

from . import alerting, clients, reports, retraining, telemetry
from .auth import client_ip, token_is_valid
from .models import (
    Alert,
    Asset,
    AuditLog,
    Batch,
    Consignment,
    DatasetVersion,
    IndustryConfig,
    LiveQualityEpisode,
    LoginAttempt,
    ModelVersion,
    QualityCheck,
    RiskAssessment,
    SensorReading,
    StorageUnit,
    UserProfile,
)
from .permissions import AdminWritePermission, RolePermission, require_role, role_of
from .risk import (
    apply_batch_risk,
    get_active_industry,
    labels_for,
    log_action,
    recompute_all,
    rules_for,
)
from .serializers import (
    AlertSerializer,
    AssetSerializer,
    AuditLogSerializer,
    BatchSerializer,
    ConsignmentSerializer,
    DatasetVersionSerializer,
    IndustryConfigSerializer,
    ModelVersionSerializer,
    QualityCheckSerializer,
    RiskAssessmentSerializer,
    SensorReadingSerializer,
    StorageUnitSerializer,
)

logger = logging.getLogger("smartmed.views")


# ---------------------------------------------------------------------------
# PWA shell + static files
# ---------------------------------------------------------------------------
def index(request):
    return render(request, "index.html")


def manifest(request):
    path = settings.BASE_DIR / "static" / "manifest.json"
    return HttpResponse(path.read_text(), content_type="application/manifest+json")


def service_worker(request):
    path = settings.BASE_DIR / "static" / "sw.js"
    return HttpResponse(path.read_text(), content_type="application/javascript")


def _request_user(request):
    """Authenticated user from session, Authorization: Token header, or ?token=."""
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.is_active:
        return user
    header = request.META.get("HTTP_AUTHORIZATION", "")
    if header.startswith("Token "):
        return token_is_valid(header[6:].strip())
    return token_is_valid(request.GET.get("token"))


def serve_evidence(request, path):
    if not _request_user(request):
        return HttpResponse("Authentication required", status=401)
    name = os.path.basename(path)
    file_path = Path(settings.EVIDENCE_DIR) / name
    if not file_path.exists():
        raise Http404("evidence not found")
    ctype = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
    return FileResponse(open(file_path, "rb"), content_type=ctype)


def media_file(request, path):
    if not _request_user(request):
        return HttpResponse("Authentication required", status=401)
    base = Path(settings.MEDIA_ROOT).resolve()
    target = (base / path).resolve()
    if target != base and base not in target.parents:
        raise Http404("not found")
    if not target.is_file():
        raise Http404("not found")
    ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    return FileResponse(open(target, "rb"), content_type=ctype)


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def health_view(request):
    return Response({"status": "ok", "service": "smartmed-core"})


# ---------------------------------------------------------------------------
# Auth + RBAC
# ---------------------------------------------------------------------------
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def login_view(request):
    username = str(request.data.get("username", "")).strip()
    password = request.data.get("password", "")
    ip = client_ip(request)
    max_attempts = int(getattr(settings, "LOGIN_LOCKOUT_MAX_ATTEMPTS", 5))
    lock_minutes = int(getattr(settings, "LOGIN_LOCKOUT_MINUTES", 15))
    now = timezone.now()
    key = username.lower()
    attempt = LoginAttempt.objects.filter(username=key, ip_address=ip).first()
    if attempt and attempt.locked_until and attempt.locked_until > now:
        wait = int((attempt.locked_until - now).total_seconds()) + 1
        log_action(None, "LOGIN_FAILED", "User", "", username, f"locked ip={ip}", ip)
        resp = Response(
            {"detail": f"Too many failed login attempts. Try again in {wait} seconds."},
            status=http_status.HTTP_429_TOO_MANY_REQUESTS,
        )
        resp["Retry-After"] = str(wait)
        return resp
    user = authenticate(username=username, password=password)
    if user is None:
        if attempt is None:
            attempt = LoginAttempt(username=key, ip_address=ip, failed_count=0)
        if attempt.locked_until and attempt.locked_until <= now:
            attempt.failed_count = 0
            attempt.locked_until = None
        attempt.failed_count += 1
        attempt.last_failed_at = now
        locked = attempt.failed_count >= max_attempts
        if locked:
            attempt.locked_until = now + timedelta(minutes=lock_minutes)
        attempt.save()
        log_action(None, "LOGIN_FAILED", "User", "", username,
                   f"failed attempt {attempt.failed_count}/{max_attempts} ip={ip}", ip)
        if locked:
            resp = Response(
                {"detail": f"Too many failed login attempts. Account locked for {lock_minutes} minutes."},
                status=http_status.HTTP_429_TOO_MANY_REQUESTS,
            )
            resp["Retry-After"] = str(lock_minutes * 60)
            return resp
        return Response({"detail": "Invalid credentials"}, status=http_status.HTTP_401_UNAUTHORIZED)
    # Success: clear lockout counter and issue a fresh non-expired token.
    LoginAttempt.objects.filter(username=key, ip_address=ip).delete()
    Token.objects.filter(user=user).delete()
    token = Token.objects.create(user=user)
    profile, _ = UserProfile.objects.get_or_create(user=user, defaults={"role": "admin" if user.is_superuser else "viewer"})
    log_action(user, "LOGIN", "User", user.id, user.username, f"ip={ip}", ip)
    industry = get_active_industry()
    return Response({
        "token": token.key,
        "user": {"id": user.id, "username": user.username, "role": role_of(user), "role_display": profile.get_role_display()},
        "labels": labels_for(industry),
        "rules": rules_for(industry),
    })


@api_view(["POST"])
def logout_view(request):
    ip = client_ip(request)
    Token.objects.filter(user=request.user).delete()
    log_action(request.user, "LOGOUT", "User", request.user.id, request.user.username, f"ip={ip}", ip)
    return Response({"detail": "logged out"})


@api_view(["POST"])
def change_password_view(request):
    ip = client_ip(request)
    old_password = request.data.get("old_password", "")
    new_password = request.data.get("new_password", "")
    if not request.user.check_password(old_password):
        return Response({"detail": "Current password is incorrect"}, status=400)
    if not new_password:
        return Response({"detail": "new_password is required"}, status=400)
    try:
        validate_password(new_password, request.user)
    except ValidationError as exc:
        return Response({"detail": " ".join(exc.messages)}, status=400)
    request.user.set_password(new_password)
    request.user.save(update_fields=["password"])
    # Invalidate all existing tokens and issue a new one.
    Token.objects.filter(user=request.user).delete()
    token = Token.objects.create(user=request.user)
    log_action(request.user, "PASSWORD_CHANGED", "User", request.user.id,
               request.user.username, f"ip={ip}", ip)
    return Response({"detail": "Password changed", "token": token.key})



@api_view(["GET"])
def me_view(request):
    industry = get_active_industry()
    return Response({
        "user": {"id": request.user.id, "username": request.user.username, "role": role_of(request.user)},
        "industry": IndustryConfigSerializer(industry).data if industry else None,
        "labels": labels_for(industry),
        "rules": rules_for(industry),
    })


# ---------------------------------------------------------------------------
# CRUD ViewSets (generic models)
# ---------------------------------------------------------------------------
class BaseRoleViewSet(viewsets.ModelViewSet):
    permission_classes = [RolePermission]
    write_roles = ("admin", "store_manager")


class IndustryViewSet(BaseRoleViewSet):
    queryset = IndustryConfig.objects.all()
    serializer_class = IndustryConfigSerializer
    write_roles = ("admin",)


class StorageUnitViewSet(BaseRoleViewSet):
    queryset = StorageUnit.objects.all()
    serializer_class = StorageUnitSerializer
    write_roles = ("admin", "store_manager")


class AssetViewSet(BaseRoleViewSet):
    queryset = Asset.objects.all()
    serializer_class = AssetSerializer
    write_roles = ("admin", "store_manager")


class ConsignmentViewSet(BaseRoleViewSet):
    queryset = Consignment.objects.all()
    serializer_class = ConsignmentSerializer
    write_roles = ("admin", "store_manager")


class BatchViewSet(BaseRoleViewSet):
    queryset = Batch.objects.select_related("asset", "storage_unit", "consignment").all()
    serializer_class = BatchSerializer
    write_roles = ("admin", "store_manager")


class SensorReadingViewSet(BaseRoleViewSet):
    queryset = SensorReading.objects.select_related("storage_unit").all()
    serializer_class = SensorReadingSerializer
    write_roles = ("admin", "store_manager")


class QualityCheckViewSet(BaseRoleViewSet):
    queryset = QualityCheck.objects.select_related("batch__asset").all()
    serializer_class = QualityCheckSerializer
    write_roles = ("admin", "store_manager")


class RiskAssessmentViewSet(BaseRoleViewSet):
    queryset = RiskAssessment.objects.select_related("batch__asset").all()
    serializer_class = RiskAssessmentSerializer
    write_roles = ("admin", "store_manager")


class AlertViewSet(BaseRoleViewSet):
    queryset = Alert.objects.select_related("batch__asset", "acknowledged_by").all()
    serializer_class = AlertSerializer
    write_roles = ("admin", "store_manager")

    def get_queryset(self):
        qs = super().get_queryset()
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        alert_type = self.request.query_params.get("type")
        if alert_type:
            qs = qs.filter(alert_type=alert_type)
        return qs


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("user").all()
    serializer_class = AuditLogSerializer
    permission_classes = [RolePermission]


class DatasetVersionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = DatasetVersion.objects.select_related("created_by").all()
    serializer_class = DatasetVersionSerializer
    permission_classes = [RolePermission]


class ModelVersionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = ModelVersion.objects.select_related("created_by", "dataset").all()
    serializer_class = ModelVersionSerializer
    permission_classes = [RolePermission]


# ---------------------------------------------------------------------------
# Industry switching
# ---------------------------------------------------------------------------
@api_view(["POST"])
def activate_industry(request, pk=None):
    if not require_role(request.user, "admin"):
        return Response({"detail": "Admin role required"}, status=403)
    ind = IndustryConfig.objects.filter(pk=pk).first()
    if not ind:
        return Response({"detail": "Industry not found"}, status=404)
    ind.is_active = True
    ind.save()
    log_action(request.user, "INDUSTRY_ACTIVATED", "IndustryConfig", ind.id, ind.name)
    return Response({"active": IndustryConfigSerializer(ind).data, "labels": labels_for(ind), "rules": rules_for(ind)})


@api_view(["GET"])
def active_config(request):
    ind = get_active_industry()
    return Response({
        "industry": IndustryConfigSerializer(ind).data if ind else None,
        "labels": labels_for(ind),
        "rules": rules_for(ind),
    })


# ---------------------------------------------------------------------------
# Consignment receive -> batch split -> storage allocation
# ---------------------------------------------------------------------------
def _parse_date(value):
    if not value:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


@api_view(["POST"])
def receive_consignment(request):
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    data = request.data
    supplier = (data.get("supplier") or "").strip()
    if not supplier:
        return Response({"detail": "supplier is required"}, status=400)
    batches_in = data.get("batches") or []
    if not batches_in:
        return Response({"detail": "At least one batch is required"}, status=400)
    industry = get_active_industry()
    consignment_no = data.get("consignment_no") or f"CN-{timezone.now().strftime('%Y%m%d%H%M%S%f')}"
    with transaction.atomic():
        consignment = Consignment.objects.create(
            consignment_no=consignment_no,
            supplier=supplier,
            invoice_no=data.get("invoice_no", ""),
            received_by=request.user,
            industry=industry,
            notes=data.get("notes", ""),
            status="received",
        )
        created_batches = []
        for b in batches_in:
            asset = None
            if b.get("asset_id"):
                asset = Asset.objects.filter(pk=b["asset_id"]).first()
            if asset is None and b.get("asset_name"):
                code = b.get("asset_code") or f"AST-{Asset.objects.count() + 1:04d}"
                asset, _ = Asset.objects.get_or_create(
                    code=code,
                    defaults={"name": b["asset_name"], "category": b.get("category", ""),
                              "industry": industry, "unit": b.get("unit", "units")},
                )
            if asset is None:
                transaction.set_rollback(True)
                return Response({"detail": "Each batch needs asset_id or asset_name"}, status=400)
            if not b.get("batch_no") or not b.get("expiry_date"):
                transaction.set_rollback(True)
                return Response({"detail": "Each batch needs batch_no and expiry_date"}, status=400)
            try:
                mfg_date = _parse_date(b.get("mfg_date"))
                expiry_date = _parse_date(b["expiry_date"])
            except ValueError:
                transaction.set_rollback(True)
                return Response({"detail": "Invalid date format; use YYYY-MM-DD"}, status=400)
            if mfg_date and expiry_date <= mfg_date:
                transaction.set_rollback(True)
                return Response({"detail": "expiry_date must be after mfg_date"}, status=400)
            storage_unit = None
            if b.get("storage_unit_id"):
                storage_unit = StorageUnit.objects.filter(pk=b["storage_unit_id"]).first()
            batch = Batch.objects.create(
                consignment=consignment,
                asset=asset,
                storage_unit=storage_unit,
                batch_no=str(b["batch_no"]),
                quantity=int(b.get("quantity", 0)),
                unit=b.get("unit", asset.unit),
                mfg_date=mfg_date,
                expiry_date=expiry_date,
                purchase_cost=float(b.get("purchase_cost", 0) or 0),
            )
            apply_batch_risk(batch, industry)
            created_batches.append(batch)
        log_action(request.user, "CONSIGNMENT_RECEIVED", "Consignment", consignment.id,
                   f"{consignment.consignment_no} batches={len(created_batches)}")
    # alert automation catches any new expiring/expired batches
    alerting.run_alert_automation()
    return Response({
        "consignment": ConsignmentSerializer(consignment).data,
        "batches": BatchSerializer(created_batches, many=True).data,
        "next_step": "POST /api/consignments/{id}/split/ or /api/batches/{id}/allocate/",
    }, status=201)


@api_view(["POST"])
def split_consignment(request, pk):
    """Split a consignment into additional batches (batch split stage)."""
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    consignment = Consignment.objects.filter(pk=pk).first()
    if not consignment:
        return Response({"detail": "Consignment not found"}, status=404)
    splits = request.data.get("batches") or request.data.get("splits") or []
    if not splits:
        return Response({"detail": "batches list required"}, status=400)
    industry = get_active_industry()
    created = []
    with transaction.atomic():
        for s in splits:
            asset = Asset.objects.filter(pk=s.get("asset_id")).first() if s.get("asset_id") else None
            if asset is None and s.get("asset_name"):
                asset = Asset.objects.filter(name__iexact=s["asset_name"]).first()
            if asset is None:
                return Response({"detail": "Unknown asset in split"}, status=400)
            storage_unit = StorageUnit.objects.filter(pk=s["storage_unit_id"]).first() if s.get("storage_unit_id") else None
            batch = Batch.objects.create(
                consignment=consignment, asset=asset, storage_unit=storage_unit,
                batch_no=str(s.get("batch_no") or f"{consignment.consignment_no}-B{Batch.objects.count() + 1}"),
                quantity=int(s.get("quantity", 0)), unit=s.get("unit", asset.unit),
                mfg_date=_parse_date(s.get("mfg_date")), expiry_date=_parse_date(s.get("expiry_date") or date.today()),
                purchase_cost=float(s.get("purchase_cost", 0) or 0),
            )
            apply_batch_risk(batch, industry)
            created.append(batch)
        consignment.status = "split"
        consignment.save(update_fields=["status"])
        log_action(request.user, "CONSIGNMENT_SPLIT", "Consignment", consignment.id,
                   f"created batches={len(created)}")
    return Response({"consignment": ConsignmentSerializer(consignment).data,
                     "batches": BatchSerializer(created, many=True).data}, status=201)


@api_view(["POST"])
def split_batch(request, pk):
    """Split an existing batch quantity into a new child batch (FEFO-safe)."""
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    batch = Batch.objects.filter(pk=pk).select_related("asset").first()
    if not batch:
        return Response({"detail": "Batch not found"}, status=404)
    qty = int(request.data.get("quantity", 0))
    if qty <= 0 or qty >= batch.quantity:
        return Response({"detail": "Split quantity must be > 0 and < batch quantity"}, status=400)
    with transaction.atomic():
        batch.quantity -= qty
        batch.save(update_fields=["quantity", "updated_at"])
        child = Batch.objects.create(
            consignment=batch.consignment, asset=batch.asset, storage_unit=batch.storage_unit,
            batch_no=str(request.data.get("batch_no") or f"{batch.batch_no}-S{Batch.objects.count() + 1}"),
            quantity=qty, unit=batch.unit, mfg_date=batch.mfg_date,
            expiry_date=_parse_date(request.data.get("expiry_date")) or batch.expiry_date,
            purchase_cost=batch.purchase_cost,
        )
        apply_batch_risk(batch)
        apply_batch_risk(child)
        log_action(request.user, "BATCH_SPLIT", "Batch", batch.id, f"child={child.batch_no} qty={qty}")
    return Response({"parent": BatchSerializer(batch).data, "child": BatchSerializer(child).data}, status=201)


def _allocate_batch(batch, storage_unit, user):
    total_used = sum(b.quantity for b in storage_unit.batches.all() if b.id != batch.id)
    if total_used + batch.quantity > storage_unit.capacity:
        raise ValidationError(
            f"Storage unit capacity exceeded: used {total_used} + {batch.quantity} > capacity {storage_unit.capacity}"
        )
    batch.storage_unit = storage_unit
    batch.save(update_fields=["storage_unit", "updated_at"])
    if batch.consignment:
        cons = batch.consignment
        if not cons.batches.filter(storage_unit__isnull=True).exists():
            cons.status = "allocated"
            cons.save(update_fields=["status"])
    log_action(user, "STORAGE_ALLOCATED", "Batch", batch.id,
               f"{batch.batch_no} -> {storage_unit.name} ({storage_unit.code})")


@api_view(["POST"])
def allocate_batch(request, pk):
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    batch = Batch.objects.filter(pk=pk).first()
    if not batch:
        return Response({"detail": "Batch not found"}, status=404)
    unit = StorageUnit.objects.filter(pk=request.data.get("storage_unit_id")).first()
    if not unit:
        return Response({"detail": "storage_unit_id is required"}, status=400)
    try:
        _allocate_batch(batch, unit, request.user)
    except ValidationError as exc:
        return Response({"detail": "; ".join(exc.messages)}, status=400)
    batch.refresh_from_db()
    return Response({"batch": BatchSerializer(batch).data})


@api_view(["POST"])
def allocate_consignment(request, pk):
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    consignment = Consignment.objects.filter(pk=pk).first()
    if not consignment:
        return Response({"detail": "Consignment not found"}, status=404)
    unit = StorageUnit.objects.filter(pk=request.data.get("storage_unit_id")).first()
    if not unit:
        return Response({"detail": "storage_unit_id is required"}, status=400)
    try:
        with transaction.atomic():
            for batch in consignment.batches.all():
                _allocate_batch(batch, unit, request.user)
    except ValidationError as exc:
        return Response({"detail": "; ".join(exc.messages)}, status=400)
    return Response({"consignment": ConsignmentSerializer(consignment).data,
                     "batches": BatchSerializer(consignment.batches.all(), many=True).data})


# ---------------------------------------------------------------------------
# Quality CV upload, expiry OCR upload, temperature check
# ---------------------------------------------------------------------------
@api_view(["POST"])
def quality_check_upload(request, pk=None):
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    batch = Batch.objects.filter(pk=pk).select_related("asset", "storage_unit").first()
    if not batch:
        return Response({"detail": "Batch not found"}, status=404)
    upload = request.FILES.get("file") or request.FILES.get("image")
    if not upload:
        return Response({"detail": "file upload required"}, status=400)
    category = request.data.get("category") or ("strip" if batch.asset.category.lower().startswith("strip") else "pill")
    industry = get_active_industry()
    sector = industry.code if industry else ""
    cv_start = time.perf_counter()
    try:
        result = clients.call_quality(
            upload.read(), upload.name, category=category,
            batch_expiry=batch.expiry_date.isoformat(), batch_id=batch.id,
        )
    except clients.ServiceError as exc:
        return Response({"detail": str(exc)}, status=503)
    cv_latency_ms = round((time.perf_counter() - cv_start) * 1000.0, 2)
    telemetry.set_attribute("smartmed.batch_id", batch.id)
    telemetry.set_attribute("smartmed.sector", sector)
    telemetry.set_attribute("cv.latency_ms", cv_latency_ms)
    telemetry.set_attribute("cv.confidence", float(result.get("confidence", 0.0) or 0.0))
    telemetry.set_attribute("cv.defect_detected", bool(result.get("defect_detected")))
    logger.info(
        "CV quality check",
        extra={
            "event": "cv_quality", "batch_id": batch.id, "sector": sector,
            "ocr_cv_latency_ms": cv_latency_ms,
            "confidence": float(result.get("confidence", 0.0) or 0.0),
            "defect_detected": bool(result.get("defect_detected")),
            "status": result.get("status"),
        },
    )
    check = QualityCheck.objects.create(
        batch=batch, check_type="quality", status=result.get("status", "review"),
        confidence=result.get("confidence", 0.0), evidence_image=result.get("evidence_image", ""),
        extracted_text=result.get("extracted_text", ""), risk=result.get("risk", "Normal"),
        source_repo=result.get("source_repo", ""), details=result, created_by=request.user,
    )
    if result.get("defect_detected"):
        batch.quality_status = "flagged"
        batch.quality_notes = f"CV defect: {result.get('defect_type')} (conf {result.get('confidence')})"
    else:
        batch.quality_status = "pass"
        batch.quality_notes = "CV quality check passed"
    batch.save(update_fields=["quality_status", "quality_notes", "updated_at"])
    risk = apply_batch_risk(batch)
    log_action(request.user, "QUALITY_CHECK", "Batch", batch.id,
               f"status={check.status} defect={result.get('defect_detected')} risk={risk['status']}")
    autom = alerting.run_alert_automation()
    return Response({
        "fixed_response": result,
        "quality_check": QualityCheckSerializer(check).data,
        "batch": BatchSerializer(batch).data,
        "risk": risk,
        "alerts_created": autom["created"],
    }, status=201)


@api_view(["POST"])
def expiry_scan_upload(request, pk=None):
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    batch = Batch.objects.filter(pk=pk).select_related("asset").first()
    if not batch:
        return Response({"detail": "Batch not found"}, status=404)
    upload = request.FILES.get("file") or request.FILES.get("image")
    if not upload:
        return Response({"detail": "file upload required"}, status=400)
    industry = get_active_industry()
    sector = industry.code if industry else ""
    rules = rules_for(industry)
    ocr_start = time.perf_counter()
    try:
        result = clients.call_expiry(
            upload.read(), upload.name, batch_expiry=batch.expiry_date.isoformat(), batch_id=batch.id,
            warn_days=int(rules.get("expiry_warning_days", 30)),
            critical_days=int(rules.get("expiry_critical_days", 7)),
        )
    except clients.ServiceError as exc:
        return Response({"detail": str(exc)}, status=503)
    ocr_latency_ms = round((time.perf_counter() - ocr_start) * 1000.0, 2)
    telemetry.set_attribute("smartmed.batch_id", batch.id)
    telemetry.set_attribute("smartmed.sector", sector)
    telemetry.set_attribute("ocr.latency_ms", ocr_latency_ms)
    telemetry.set_attribute("ocr.confidence", float(result.get("confidence", 0.0) or 0.0))
    extracted_expiry = None
    if result.get("expiry_date"):
        try:
            extracted_expiry = _parse_date(result["expiry_date"])
        except Exception:
            extracted_expiry = None
    check = QualityCheck.objects.create(
        batch=batch, check_type="expiry", status=result.get("status", "review"),
        confidence=result.get("confidence", 0.0), evidence_image=result.get("evidence_image", ""),
        extracted_text=result.get("extracted_text", ""), extracted_expiry=extracted_expiry,
        risk=result.get("risk", "Normal"), source_repo=result.get("source_repo", ""),
        details=result, created_by=request.user,
    )
    if extracted_expiry and not result.get("parsed_from_batch") and result.get("status") == "ok":
        batch.expiry_date = extracted_expiry
        batch.save(update_fields=["expiry_date", "updated_at"])
    if result.get("status") == "review":
        batch.quality_status = "review"
    elif result.get("status") == "ok" and batch.quality_status == "review":
        batch.quality_status = "pass"
    batch.save(update_fields=["quality_status", "updated_at"])
    confirmed = bool(result.get("status") == "ok" and extracted_expiry is not None)
    telemetry.record_expiry_confirmed(confirmed, "smartmed-expiry")
    telemetry.set_attribute("expiry.confirmed", confirmed)
    logger.info(
        "Expiry OCR scan",
        extra={
            "event": "expiry_ocr", "batch_id": batch.id, "sector": sector,
            "ocr_cv_latency_ms": ocr_latency_ms,
            "confidence": float(result.get("confidence", 0.0) or 0.0),
            "expiry_confirmed": confirmed, "status": result.get("status"),
        },
    )
    risk = apply_batch_risk(batch)
    log_action(request.user, "EXPIRY_SCAN", "Batch", batch.id,
               f"extracted={result.get('expiry_date')} status={result.get('status')} risk={risk['status']}")
    autom = alerting.run_alert_automation()
    return Response({
        "fixed_response": result,
        "quality_check": QualityCheckSerializer(check).data,
        "batch": BatchSerializer(batch).data,
        "risk": risk,
        "alerts_created": autom["created"],
    }, status=201)


@api_view(["POST"])
def live_quality_frame(request):
    """Live browser-camera quality frame: analyze, return overlay data, auto-log defects."""
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    upload = request.FILES.get("file") or request.FILES.get("image")
    if not upload:
        return Response({"detail": "file upload required"}, status=400)
    batch = Batch.objects.filter(pk=request.data.get("batch_id")).select_related("asset", "storage_unit").first()
    if not batch:
        return Response({"detail": "batch_id is required"}, status=400)
    industry = get_active_industry()
    sector = industry.code if industry else ""
    category = request.data.get("category") or (
        "strip" if batch.asset.category.lower().startswith("strip") else "pill"
    )
    frame_start = time.perf_counter()
    try:
        result = clients.call_quality(
            upload.read(), upload.name or "live_frame.jpg", category=category,
            batch_expiry=batch.expiry_date.isoformat(), batch_id=batch.id,
        )
    except clients.ServiceError as exc:
        return Response({"detail": str(exc)}, status=503)
    latency_ms = round((time.perf_counter() - frame_start) * 1000.0, 2)
    svc_status = str(result.get("status", "review")).lower()
    defect = bool(result.get("defect_detected")) or svc_status == "defect"
    if svc_status == "pass":
        label = "PASS"
    elif defect:
        label = "DEFECT"
    else:
        label = "REVIEW"
    logged = False
    check = None
    alerts_created = []
    risk_result = None
    stream_id = str(request.data.get("stream_id") or "default")[:80]
    with transaction.atomic():
        episode, _ = LiveQualityEpisode.objects.get_or_create(
            batch=batch, stream_id=stream_id,
        )
        episode = LiveQualityEpisode.objects.select_for_update().get(pk=episode.pk)
        if defect:
            # One defect log + alert per continuous defect episode per live stream.
            # A PASS/REVIEW frame clears the episode, so the next defect logs once.
            if not episode.defect_active:
                check = QualityCheck.objects.create(
                    batch=batch, check_type="quality", status="defect",
                    confidence=result.get("confidence", 0.0),
                    evidence_image=result.get("evidence_image", ""),
                    extracted_text=result.get("extracted_text", ""),
                    risk=result.get("risk", "Quality Review Required"),
                    source_repo=result.get("source_repo", ""), details=result,
                    created_by=request.user,
                )
                batch.quality_status = "flagged"
                batch.quality_notes = f"Live CV defect: {result.get('defect_type')} (conf {result.get('confidence')})"
                batch.save(update_fields=["quality_status", "quality_notes", "updated_at"])
                risk_result = apply_batch_risk(batch, industry)
                log_action(request.user, "LIVE_QUALITY_DEFECT", "Batch", batch.id,
                           f"status=defect defect={result.get('defect_type')} confidence={result.get('confidence')}")
                autom = alerting.run_alert_automation()
                alerts_created = autom["created"]
                logged = True
            if not episode.defect_active:
                episode.defect_active = True
                episode.save(update_fields=["defect_active", "updated_at"])
        elif episode.defect_active:
            episode.defect_active = False
            episode.save(update_fields=["defect_active", "updated_at"])
    telemetry.set_attribute("smartmed.batch_id", batch.id)
    telemetry.set_attribute("smartmed.sector", sector)
    telemetry.set_attribute("cv.latency_ms", latency_ms)
    telemetry.set_attribute("cv.confidence", float(result.get("confidence", 0.0) or 0.0))
    telemetry.set_attribute("cv.defect_detected", defect)
    logger.info(
        "Live CV quality frame",
        extra={
            "event": "live_quality", "batch_id": batch.id, "sector": sector,
            "label": label, "confidence": float(result.get("confidence", 0.0) or 0.0),
            "latency_ms": latency_ms, "defect_detected": defect, "logged": logged,
        },
    )
    if risk_result:
        risk_status = risk_result["status"]
    else:
        risk_status = result.get("risk") or batch.risk_status
    return Response({
        "status": svc_status,
        "label": label,
        "confidence": float(result.get("confidence", 0.0) or 0.0),
        "latency_ms": latency_ms,
        "defect_detected": defect,
        "defect_type": result.get("defect_type", "none"),
        "risk": risk_status,
        "evidence_image": result.get("evidence_image", ""),
        "source_repo": result.get("source_repo", ""),
        "batch_id": batch.id,
        "logged": logged,
        "quality_check_id": check.id if check else None,
        "alerts_created": alerts_created,
    })


@api_view(["POST"])
def live_expiry_frame(request):
    """Live browser-camera expiry frame. Never falls back to the batch date."""
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    upload = request.FILES.get("file") or request.FILES.get("image")
    if not upload:
        return Response({"detail": "file upload required"}, status=400)
    batch = Batch.objects.filter(pk=request.data.get("batch_id")).select_related("asset").first()
    if not batch:
        return Response({"detail": "batch_id is required"}, status=400)
    industry = get_active_industry()
    sector = industry.code if industry else ""
    rules = rules_for(industry)
    frame_start = time.perf_counter()
    try:
        result = clients.call_expiry(
            upload.read(), upload.name or "live_frame.jpg",
            batch_expiry=None, batch_id=batch.id,
            warn_days=int(rules.get("expiry_warning_days", 30)),
            critical_days=int(rules.get("expiry_critical_days", 7)),
        )
    except clients.ServiceError as exc:
        return Response({"detail": str(exc)}, status=503)
    latency_ms = round((time.perf_counter() - frame_start) * 1000.0, 2)
    expiry = None
    if result.get("expiry_date") and not result.get("parsed_from_batch"):
        try:
            expiry = _parse_date(result["expiry_date"])
        except Exception:
            expiry = None
    days = (expiry - date.today()).days if expiry else None
    risk = result.get("risk") if expiry else "Quality Review Required"
    telemetry.set_attribute("smartmed.batch_id", batch.id)
    telemetry.set_attribute("smartmed.sector", sector)
    telemetry.set_attribute("ocr.latency_ms", latency_ms)
    telemetry.set_attribute("ocr.confidence", float(result.get("confidence", 0.0) or 0.0))
    telemetry.set_attribute("expiry.confirmed", bool(expiry))
    telemetry.record_expiry_confirmed(bool(expiry), "smartmed-expiry")
    logger.info(
        "Live expiry frame",
        extra={
            "event": "live_expiry", "batch_id": batch.id, "sector": sector,
            "expiry_date": expiry.isoformat() if expiry else None,
            "days_until_expiry": days, "risk": risk,
            "confidence": float(result.get("confidence", 0.0) or 0.0),
            "latency_ms": latency_ms, "expiry_confirmed": bool(expiry),
        },
    )
    return Response({
        "status": result.get("status", "review"),
        "expiry_date": expiry.isoformat() if expiry else None,
        "extracted_expiry": expiry.isoformat() if expiry else None,
        "days_until_expiry": days,
        "risk": risk or "Quality Review Required",
        "confidence": float(result.get("confidence", 0.0) or 0.0),
        "latency_ms": latency_ms,
        "evidence_image": result.get("evidence_image", ""),
        "source_repo": result.get("source_repo", ""),
        "batch_id": batch.id,
        "parsed_from_batch": False,
    })


@api_view(["POST"])
def live_expiry_commit(request):
    """Commit the 3-frame voted expiry to the batch, log it and create alerts."""
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    data = request.data
    batch = Batch.objects.filter(pk=data.get("batch_id")).select_related("asset", "storage_unit").first()
    if not batch:
        return Response({"detail": "batch_id is required"}, status=400)
    try:
        expiry_date = _parse_date(data.get("expiry_date"))
    except ValueError:
        return Response({"detail": "Invalid expiry_date; use YYYY-MM-DD"}, status=400)
    if not expiry_date:
        return Response({"detail": "expiry_date is required"}, status=400)
    if batch.mfg_date and expiry_date <= batch.mfg_date:
        return Response({"detail": "expiry_date must be after mfg_date"}, status=400)
    # Idempotent commit: a repeated commit for the same batch/date must not add
    # another QualityCheck, batch update or alert.
    existing = QualityCheck.objects.filter(
        batch=batch, check_type="expiry", source_repo="live-camera-3frame-vote",
        extracted_expiry=expiry_date,
        created_at__gte=timezone.now() - timedelta(minutes=10),
    ).order_by("-created_at").first()
    if existing:
        return Response({
            "batch": BatchSerializer(batch).data,
            "quality_check": QualityCheckSerializer(existing).data,
            "risk": {"status": batch.risk_status, "days_to_expiry": (batch.expiry_date - date.today()).days},
            "alerts_created": [],
            "alerts": [],
            "already_committed": True,
        })
    try:
        confidence = float(data.get("confidence", 0.0) or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    evidence_image = str(data.get("evidence_image") or "")[:255]
    votes = data.get("votes") or []
    if not isinstance(votes, list):
        votes = [str(votes)]
    commit_token = str(data.get("commit_token") or "")[:80]
    industry = get_active_industry()
    sector = industry.code if industry else ""
    rules = rules_for(industry)
    days = (expiry_date - date.today()).days
    if days < 0:
        ocr_risk = "Expired"
    elif days <= int(rules.get("expiry_critical_days", 7)):
        ocr_risk = "Critical"
    elif days <= int(rules.get("expiry_warning_days", 30)):
        ocr_risk = "Expiring Soon"
    else:
        ocr_risk = "Normal"
    with transaction.atomic():
        check = QualityCheck.objects.create(
            batch=batch, check_type="expiry", status="ok", confidence=confidence,
            evidence_image=evidence_image,
            extracted_text=f"Live camera 3-frame vote: {votes}",
            extracted_expiry=expiry_date, risk=ocr_risk,
            source_repo="live-camera-3frame-vote",
            details={"votes": votes, "expiry_date": expiry_date.isoformat(),
                     "confidence": confidence, "source": "live_camera",
                     "commit_token": commit_token},
            created_by=request.user,
        )
        batch.expiry_date = expiry_date
        if batch.quality_status == "review":
            batch.quality_status = "pass"
        batch.save(update_fields=["expiry_date", "quality_status", "updated_at"])
        risk = apply_batch_risk(batch, industry)
        log_action(request.user, "LIVE_EXPIRY_COMMIT", "Batch", batch.id,
                   f"expiry={expiry_date} confidence={confidence} votes={len(votes)}")
    autom = alerting.run_alert_automation()
    alert_ids = list(autom["created"]) + list(
        Alert.objects.filter(batch=batch, alert_type__in=["expiry_30", "expiry_7", "expired"])
        .values_list("id", flat=True)
    )
    alerts = Alert.objects.filter(id__in=alert_ids)
    telemetry.set_attribute("smartmed.batch_id", batch.id)
    telemetry.set_attribute("smartmed.sector", sector)
    logger.info(
        "Live expiry committed",
        extra={"event": "live_expiry_commit", "batch_id": batch.id, "sector": sector,
               "expiry_date": expiry_date.isoformat(), "days_until_expiry": days,
               "confidence": confidence, "votes": len(votes),
               "alerts_created": len(autom["created"])},
    )
    return Response({
        "batch": BatchSerializer(batch).data,
        "quality_check": QualityCheckSerializer(check).data,
        "risk": risk,
        "days_until_expiry": days,
        "alerts_created": autom["created"],
        "alerts": [
            {"id": a.id, "alert_type": a.alert_type, "severity": a.severity, "message": a.message}
            for a in alerts
        ],
        "already_committed": False,
    }, status=201)


@api_view(["POST"])
def sensor_reading_create(request):
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    data = request.data
    unit = StorageUnit.objects.filter(pk=data.get("storage_unit_id")).first()
    if not unit:
        return Response({"detail": "storage_unit_id is required"}, status=400)
    try:
        value = float(data.get("value"))
    except (TypeError, ValueError):
        return Response({"detail": "numeric value is required"}, status=400)
    batch = None
    if data.get("batch_id"):
        batch = Batch.objects.filter(pk=data["batch_id"]).first()
    industry = get_active_industry()
    rules = rules_for(industry)
    min_temp = float(data.get("min_temp", unit.temp_min if unit.temp_min is not None else rules.get("temperature_min", 2)))
    max_temp = float(data.get("max_temp", unit.temp_max if unit.temp_max is not None else rules.get("temperature_max", 8)))
    history = list(
        SensorReading.objects.filter(storage_unit=unit, unit=data.get("unit", "C")).order_by("-timestamp")[:50].values_list("value", flat=True)
    )[::-1]
    try:
        result = clients.call_temperature(
            value=value, unit=data.get("unit", "C"), timestamp=data.get("timestamp"),
            min_temp=min_temp, max_temp=max_temp, history=history, storage_unit=unit.code,
        )
    except clients.ServiceError as exc:
        return Response({"detail": str(exc)}, status=503)
    ts = timezone.now()
    if data.get("timestamp"):
        try:
            ts = datetime.fromisoformat(str(data["timestamp"]).replace("Z", "+00:00"))
        except Exception:
            ts = timezone.now()
    reading = SensorReading.objects.create(
        storage_unit=unit, batch=batch, value=value, unit=data.get("unit", "C"), timestamp=ts,
        source=data.get("source", "sensor"), anomaly=bool(result.get("anomaly")),
        risk=result.get("risk", "Normal"), raw_response=result, created_by=request.user,
    )
    check = None
    affected = [batch] if batch else list(unit.batches.select_related("asset"))
    if batch:
        check = QualityCheck.objects.create(
            batch=batch, check_type="temperature", status=result.get("status", "normal"),
            confidence=result.get("confidence", 0.0), extracted_text=result.get("extracted_text", ""),
            risk=result.get("risk", "Normal"), source_repo=result.get("source_repo", ""),
            details=result, created_by=request.user,
        )
    risks = []
    for b in affected:
        risks.append({"batch_id": b.id, "batch_no": b.batch_no, **apply_batch_risk(b, industry)})
    log_action(request.user, "SENSOR_READING", "StorageUnit", unit.id,
               f"value={value}{reading.unit} anomaly={reading.anomaly}")
    sector = industry.code if industry else ""
    telemetry.record_hardware_reading(breach=bool(reading.anomaly), sector=sector, unit=unit.code)
    telemetry.set_attribute("smartmed.sector", sector)
    telemetry.set_attribute("smartmed.storage_unit", unit.code)
    telemetry.set_attribute("hardware.anomaly", bool(reading.anomaly))
    logger.info(
        "Hardware temperature reading",
        extra={
            "event": "hardware_reading", "sector": sector, "storage_unit": unit.code,
            "value": value, "unit": reading.unit, "anomaly": bool(reading.anomaly),
            "threshold_breach": bool(result.get("threshold_breach")),
            "batch_id": batch.id if batch else None,
        },
    )
    if reading.anomaly:
        logger.warning(
            "Hardware breach detected",
            extra={
                "event": "hardware_breach", "sector": sector, "storage_unit": unit.code,
                "value": value, "unit": reading.unit, "risk": reading.risk,
                "batch_id": batch.id if batch else None,
            },
        )
    autom = alerting.run_alert_automation()
    return Response({
        "reading": SensorReadingSerializer(reading).data,
        "service_response": result,
        "quality_check": QualityCheckSerializer(check).data if check else None,
        "batch_risks": risks,
        "alerts_created": autom["created"],
    }, status=201)


@api_view(["GET", "POST"])
def batch_risk_view(request, pk):
    batch = Batch.objects.filter(pk=pk).select_related("asset").first()
    if not batch:
        return Response({"detail": "Batch not found"}, status=404)
    if request.method == "POST":
        if not require_role(request.user, "admin", "store_manager"):
            return Response({"detail": "Store Manager or Admin role required"}, status=403)
        result = apply_batch_risk(batch)
        alerting.run_alert_automation()
        return Response({"batch": BatchSerializer(batch).data, "risk": result})
    result = apply_batch_risk(batch, save=False, create_assessment=False)
    return Response({"batch": BatchSerializer(batch).data, "risk": result})


# ---------------------------------------------------------------------------
# Alerts automation
# ---------------------------------------------------------------------------
@api_view(["POST"])
def run_alerts_view(request):
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    result = alerting.run_alert_automation()
    log_action(request.user, "ALERT_AUTOMATION_RUN", "AlertSystem", "", f"created={len(result['created'])}")
    return Response({"result": result, "alerts": AlertSerializer(Alert.objects.filter(id__in=result["created"]), many=True).data})


@api_view(["POST"])
def acknowledge_alert(request, pk):
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    alert = Alert.objects.filter(pk=pk).first()
    if not alert:
        return Response({"detail": "Alert not found"}, status=404)
    if alert.status == "acknowledged":
        return Response({"detail": "Already acknowledged", "alert": AlertSerializer(alert).data})
    result = alerting.acknowledge_alert(alert.id, request.user.id)
    alert.refresh_from_db()
    return Response({"result": {k: v for k, v in result.items() if k in ("acknowledged", "errors")},
                     "alert": AlertSerializer(alert).data})


@api_view(["POST"])
def escalate_alert(request, pk):
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    alert = Alert.objects.filter(pk=pk).first()
    if not alert:
        return Response({"detail": "Alert not found"}, status=404)
    alert = alerting.force_escalate(alert.id, request.user)
    return Response({"alert": AlertSerializer(alert).data})


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@api_view(["GET"])
def dashboard_view(request):
    industry = get_active_industry()
    rules = rules_for(industry)
    labels = labels_for(industry)
    batches = list(Batch.objects.select_related("asset", "storage_unit").all())
    risk_dist = {}
    for key in ("Normal", "Expiring Soon", "Critical", "Expired", "Quality Review Required"):
        risk_dist[key] = 0
    for b in batches:
        risk_dist[b.risk_status] = risk_dist.get(b.risk_status, 0) + 1
    today = date.today()
    upcoming = []
    for b in sorted(batches, key=lambda x: x.expiry_date)[:10]:
        upcoming.append({
            "id": b.id, "asset": b.asset.name, "batch_no": b.batch_no,
            "expiry_date": str(b.expiry_date), "days_left": b.days_until_expiry,
            "quantity": b.quantity, "risk": b.risk_status,
            "storage": b.storage_unit.name if b.storage_unit else None,
        })
    timeline = {}
    for days in range(0, 31, 5):
        start = today + timedelta(days=days)
        end = today + timedelta(days=days + 4)
        timeline[f"{start.isoformat()}..{end.isoformat()}"] = sum(
            1 for b in batches if start <= b.expiry_date <= end
        )
    alerts_open = Alert.objects.filter(status__in=["open", "escalated"]).count()
    return Response({
        "industry": IndustryConfigSerializer(industry).data if industry else None,
        "labels": labels,
        "rules": rules,
        "counts": {
            "assets": Asset.objects.count(),
            "consignments": Consignment.objects.count(),
            "batches": len(batches),
            "storage_units": StorageUnit.objects.count(),
            "open_alerts": alerts_open,
            "total_alerts": Alert.objects.count(),
            "quality_checks": QualityCheck.objects.count(),
            "sensor_readings": SensorReading.objects.count(),
            "total_units": sum(b.quantity for b in batches),
        },
        "risk_distribution": risk_dist,
        "expiring_timeline": timeline,
        "upcoming_batches": upcoming,
        "recent_alerts": AlertSerializer(Alert.objects.order_by("-created_at")[:15], many=True).data,
        "recent_checks": QualityCheckSerializer(QualityCheck.objects.order_by("-created_at")[:10], many=True).data,
        "latest_readings": SensorReadingSerializer(SensorReading.objects.order_by("-timestamp")[:10], many=True).data,
        "active_models": ModelVersionSerializer(ModelVersion.objects.filter(is_active=True), many=True).data,
        "generated_at": timezone.now().isoformat(),
    })


@api_view(["GET"])
def _monitoring_payload():
    """Build one monitoring snapshot (temperature, inventory, expiry countdown, alerts)."""
    now = timezone.now()
    # Temperature: latest reading per storage unit.
    temps = []
    for unit in StorageUnit.objects.all():
        reading = SensorReading.objects.filter(storage_unit=unit).order_by("-timestamp").first()
        temps.append({
            "storage_unit": unit.code,
            "name": unit.name,
            "value": (reading.value if reading else None),
            "unit": (reading.unit if reading else "C"),
            "anomaly": (bool(reading.anomaly) if reading else False),
            "timestamp": (reading.timestamp.isoformat() if reading else None),
            "stale": (reading is None) or ((now - reading.timestamp).total_seconds() > 15 if reading else True),
        })
    # Inventory: storage units with usage.
    inventory = []
    for unit in StorageUnit.objects.all():
        used = sum(b.quantity for b in unit.batches.all())
        inventory.append({
            "storage_unit": unit.code,
            "name": unit.name,
            "capacity": unit.capacity,
            "used": used,
            "free": max(0, (unit.capacity or 0) - used),
        })
    # Expiry countdown: batches.
    expiry = []
    for batch in Batch.objects.select_related("asset", "storage_unit").all()[:50]:
        days = (batch.expiry_date - date.today()).days if batch.expiry_date else None
        expiry.append({
            "batch_id": batch.id,
            "asset": batch.asset.name,
            "batch_no": batch.batch_no,
            "expiry_date": batch.expiry_date.isoformat() if batch.expiry_date else None,
            "days_left": days,
            "risk": batch.risk_status,
            "storage_unit": (batch.storage_unit.code if batch.storage_unit else None),
        })
    # Alerts: recent open.
    alerts = []
    for a in Alert.objects.order_by("-created_at")[:20]:
        alerts.append({
            "id": a.id,
            "alert_type": a.alert_type,
            "severity": a.severity,
            "status": a.status,
            "message": a.message,
            "created_at": a.created_at.isoformat(),
        })
    return {
        "temperature": temps,
        "inventory": inventory,
        "expiry": expiry,
        "alerts": alerts,
        "generated_at": now.isoformat(),
    }


def monitoring_stream(request):
    """Server-Sent Events stream for the real-time monitoring page."""
    user = _request_user(request)
    if not user or not user.is_active:
        return HttpResponse("Authentication required", status=401)
    def gen():
        while True:
            try:
                payload = _monitoring_payload()
                yield "event: snapshot\ndata: " + json.dumps(payload) + "\n\n"
            except Exception as exc:
                yield "event: error\ndata: " + json.dumps({"detail": str(exc)}) + "\n\n"
            time.sleep(5)
    resp = StreamingHttpResponse(gen(), content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


def service_health_view(request):
    return Response({"services": clients.service_health()})


# ---------------------------------------------------------------------------
# Retraining loop (Admin)
# ---------------------------------------------------------------------------
@api_view(["POST"])
def upload_dataset_view(request):
    if not require_role(request.user, "admin"):
        return Response({"detail": "Admin role required"}, status=403)
    upload = request.FILES.get("file")
    if not upload:
        return Response({"detail": "file upload required (zip for quality, csv for temperature)"}, status=400)
    kind = (request.data.get("kind") or "quality").lower()
    if kind not in ("quality", "temperature"):
        return Response({"detail": "kind must be quality or temperature"}, status=400)
    name = request.data.get("name") or Path(upload.name).stem
    ds = retraining.save_dataset(upload, name, kind, request.user)
    return Response({"dataset": DatasetVersionSerializer(ds).data}, status=201)


@api_view(["POST"])
def train_dataset_view(request, pk):
    if not require_role(request.user, "admin"):
        return Response({"detail": "Admin role required"}, status=403)
    ds = DatasetVersion.objects.filter(pk=pk).first()
    if not ds:
        return Response({"detail": "Dataset not found"}, status=404)
    try:
        mv = retraining.train_quality(ds, request.user) if ds.kind == "quality" else retraining.train_temperature(ds, request.user)
    except Exception as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response({"model": ModelVersionSerializer(mv).data}, status=201)


@api_view(["POST"])
def run_model_view(request, pk):
    if not require_role(request.user, "admin"):
        return Response({"detail": "Admin role required"}, status=403)
    mv = ModelVersion.objects.filter(pk=pk).first()
    if not mv:
        return Response({"detail": "Model not found"}, status=404)
    try:
        mv = retraining.run_model(mv, request.user)
    except Exception as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response({"model": ModelVersionSerializer(mv).data})


@api_view(["POST"])
def activate_model_view(request, pk):
    if not require_role(request.user, "admin"):
        return Response({"detail": "Admin role required"}, status=403)
    mv = ModelVersion.objects.filter(pk=pk).first()
    if not mv:
        return Response({"detail": "Model not found"}, status=404)
    try:
        mv = retraining.activate_model(mv, request.user)
    except Exception as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response({"model": ModelVersionSerializer(mv).data})


# ---------------------------------------------------------------------------
# Reports + replenishment
# ---------------------------------------------------------------------------
@api_view(["GET"])
def expiry_report_view(request):
    fmt = (request.query_params.get("output") or request.query_params.get("type") or "csv").lower()
    return reports.expiry_report_response("pdf" if fmt == "pdf" else "csv")


@api_view(["GET"])
def inventory_report_view(request):
    fmt = (request.query_params.get("output") or request.query_params.get("type") or "csv").lower()
    return reports.inventory_report_response("pdf" if fmt == "pdf" else "csv")


@api_view(["GET"])
def replenishment_view(request):
    return Response(reports.get_replenishment(include_all=request.query_params.get("all", "1") == "1"))


def _user_payload(u):
    role = role_of(u)
    profile = getattr(u, "profile", None)
    return {
        "id": u.id, "username": u.username, "email": u.email, "role": role,
        "role_display": profile.get_role_display() if profile else role,
        "is_active": u.is_active,
    }


@api_view(["GET", "POST"])
def users_view(request):
    if not require_role(request.user, "admin"):
        return Response({"detail": "Admin role required"}, status=403)
    if request.method == "POST":
        ip = client_ip(request)
        username = str(request.data.get("username", "")).strip()
        password = request.data.get("password", "")
        email = str(request.data.get("email", "")).strip()
        role = str(request.data.get("role", "viewer")).strip()
        valid_roles = {choice[0] for choice in UserProfile.ROLE_CHOICES}
        if not username:
            return Response({"detail": "username is required"}, status=400)
        if role not in valid_roles:
            return Response({"detail": f"role must be one of {sorted(valid_roles)}"}, status=400)
        if User.objects.filter(username__iexact=username).exists():
            return Response({"detail": "username already exists"}, status=400)
        try:
            validate_password(password)
        except ValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=400)
        new_user = User.objects.create_user(username=username, password=password, email=email)
        new_user.is_staff = role == "admin"
        new_user.is_superuser = role == "admin"
        new_user.save(update_fields=["is_staff", "is_superuser"])
        UserProfile.objects.update_or_create(user=new_user, defaults={"role": role})
        log_action(request.user, "USER_CREATED", "User", new_user.id, new_user.username,
                   f"role={role} ip={ip}", ip)
        return Response({"user": _user_payload(new_user)}, status=201)
    out = [_user_payload(u) for u in User.objects.all().select_related("profile")]
    return Response({"users": out})


@api_view(["POST"])
def deactivate_user_view(request, pk):
    if not require_role(request.user, "admin"):
        return Response({"detail": "Admin role required"}, status=403)
    ip = client_ip(request)
    target = User.objects.select_related("profile").filter(pk=pk).first()
    if not target:
        return Response({"detail": "User not found"}, status=404)
    if target.pk == request.user.pk:
        return Response({"detail": "You cannot deactivate your own account"}, status=400)
    target.is_active = False
    target.save(update_fields=["is_active"])
    Token.objects.filter(user=target).delete()
    log_action(request.user, "USER_DEACTIVATED", "User", target.id, target.username,
               f"ip={ip}", ip)
    return Response({"user": _user_payload(target)})


@api_view(["POST"])
def activate_user_view(request, pk):
    if not require_role(request.user, "admin"):
        return Response({"detail": "Admin role required"}, status=403)
    ip = client_ip(request)
    target = User.objects.select_related("profile").filter(pk=pk).first()
    if not target:
        return Response({"detail": "User not found"}, status=404)
    target.is_active = True
    target.save(update_fields=["is_active"])
    log_action(request.user, "USER_ACTIVATED", "User", target.id, target.username,
               f"ip={ip}", ip)
    return Response({"user": _user_payload(target)})


@api_view(["POST"])
def user_role_view(request, pk):
    if not require_role(request.user, "admin"):
        return Response({"detail": "Admin role required"}, status=403)
    ip = client_ip(request)
    target = User.objects.select_related("profile").filter(pk=pk).first()
    if not target:
        return Response({"detail": "User not found"}, status=404)
    role = str(request.data.get("role", "")).strip()
    valid_roles = {choice[0] for choice in UserProfile.ROLE_CHOICES}
    if role not in valid_roles:
        return Response({"detail": f"role must be one of {sorted(valid_roles)}"}, status=400)
    if target.pk == request.user.pk and role != "admin":
        return Response({"detail": "You cannot remove your own admin role"}, status=400)
    profile, _ = UserProfile.objects.get_or_create(
        user=target, defaults={"role": "admin" if target.is_superuser else "viewer"}
    )
    old_role = profile.role
    profile.role = role
    profile.save(update_fields=["role"])
    target.profile = profile  # keep cached relation in sync for the response
    if not target.is_superuser:
        target.is_staff = role == "admin"
        target.save(update_fields=["is_staff"])
    log_action(request.user, "ROLE_CHANGED", "User", target.id, target.username,
               f"{old_role}->{role} ip={ip}", ip)
    return Response({"user": _user_payload(target)})


@api_view(["POST"])
def offline_sync_view(request):
    """Client offline queue flush signal for structured logging/metrics."""
    if not require_role(request.user, "admin", "store_manager"):
        return Response({"detail": "Store Manager or Admin role required"}, status=403)
    try:
        flushed = int(request.data.get("flushed", 0) or 0)
    except (TypeError, ValueError):
        flushed = 0
    pending = request.data.get("pending", 0)
    telemetry.set_queue_depth(pending)
    logger.info(
        "Offline sync flush",
        extra={"event": "offline_sync_flush", "flushed": flushed,
               "queue_depth": int(pending or 0), "user_id": request.user.id},
    )
    return Response({"flushed": flushed, "pending": int(pending or 0)})
