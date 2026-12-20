"""Seed industries, RBAC users, storage units and the Dolo 650 Batch 1620 example."""
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from smartmed import alerting
from smartmed.models import (
    Asset,
    AuditLog,
    Batch,
    Consignment,
    IndustryConfig,
    StorageUnit,
    UserProfile,
)
from smartmed.risk import apply_batch_risk, log_action

INDUSTRIES = [
    {
        "code": "pharma", "name": "Pharma", "description": "Medicines and pharmaceutical products",
        "labels": {"asset": "Medicine", "consignment": "Consignment", "batch": "Batch",
                   "storage_unit": "Storage Unit", "expiry": "Expiry Date"},
        "rules": {"expiry_warning_days": 30, "expiry_critical_days": 7,
                  "temperature_min": 2.0, "temperature_max": 8.0,
                  "temp_excursion_status": "Quality Review Required",
                  "risk_labels": {"Normal": "Normal", "Expiring Soon": "Expiring Soon",
                                  "Critical": "Critical", "Expired": "Expired",
                                  "Quality Review Required": "Quality Review Required"}},
    },
    {
        "code": "bio", "name": "Bio", "description": "Biological samples and biologics",
        "labels": {"asset": "Biological Sample", "consignment": "Shipment", "batch": "Lot",
                   "storage_unit": "Cryo Freezer", "expiry": "Shelf-Life Date"},
        "rules": {"expiry_warning_days": 14, "expiry_critical_days": 3,
                  "temperature_min": -80.0, "temperature_max": -60.0,
                  "temp_excursion_status": "Quality Review Required",
                  "risk_labels": {"Normal": "Stable", "Expiring Soon": "Near Expiry",
                                  "Critical": "Urgent", "Expired": "Expired",
                                  "Quality Review Required": "Integrity Review"}},
    },
    {
        "code": "space", "name": "Space", "description": "Mission-critical payload components and consumables",
        "labels": {"asset": "Payload Item", "consignment": "Delivery", "batch": "Serial Lot",
                   "storage_unit": "Cleanroom Store", "expiry": "Certification Expiry"},
        "rules": {"expiry_warning_days": 60, "expiry_critical_days": 15,
                  "temperature_min": 15.0, "temperature_max": 25.0,
                  "temp_excursion_status": "Quality Review Required",
                  "risk_labels": {"Normal": "Nominal", "Expiring Soon": "Recertify Soon",
                                  "Critical": "Critical", "Expired": "Expired",
                                  "Quality Review Required": "Anomaly Review"}},
    },
    {
        "code": "nuclear", "name": "Nuclear", "description": "Radioisotopes and nuclear medicine",
        "labels": {"asset": "Isotope", "consignment": "Receipt", "batch": "Batch",
                   "storage_unit": "Shielded Cell", "expiry": "Decay Expiry"},
        "rules": {"expiry_warning_days": 3, "expiry_critical_days": 1,
                  "temperature_min": 2.0, "temperature_max": 8.0,
                  "temp_excursion_status": "Quality Review Required",
                  "risk_labels": {"Normal": "Normal", "Expiring Soon": "Decay Soon",
                                  "Critical": "Critical", "Expired": "Expired",
                                  "Quality Review Required": "Safety Review"}},
    },
    {
        "code": "oil", "name": "Oil", "description": "Lubricants, additives and drilling chemicals",
        "labels": {"asset": "Chemical Drum", "consignment": "Delivery", "batch": "Blend Batch",
                   "storage_unit": "Tank Farm", "expiry": "Retest Date"},
        "rules": {"expiry_warning_days": 45, "expiry_critical_days": 10,
                  "temperature_min": 5.0, "temperature_max": 35.0,
                  "temp_excursion_status": "Quality Review Required",
                  "risk_labels": {"Normal": "Normal", "Expiring Soon": "Retest Soon",
                                  "Critical": "Critical", "Expired": "Expired",
                                  "Quality Review Required": "QA Review"}},
    },
    {
        "code": "marine", "name": "Marine", "description": "Ship provisions and marine stores",
        "labels": {"asset": "Provision", "consignment": "Supply Delivery", "batch": "Lot",
                   "storage_unit": "Ship Store", "expiry": "Best Before"},
        "rules": {"expiry_warning_days": 21, "expiry_critical_days": 5,
                  "temperature_min": 2.0, "temperature_max": 8.0,
                  "temp_excursion_status": "Quality Review Required",
                  "risk_labels": {"Normal": "Fit", "Expiring Soon": "Use Soon",
                                  "Critical": "Critical", "Expired": "Expired",
                                  "Quality Review Required": "Inspect"}},
    },
    {
        "code": "motorsports", "name": "Motorsports", "description": "Race compounds, fuels and components",
        "labels": {"asset": "Race Part", "consignment": "Delivery", "batch": "Lot No",
                   "storage_unit": "Pit Store", "expiry": "Use-By Date"},
        "rules": {"expiry_warning_days": 30, "expiry_critical_days": 7,
                  "temperature_min": 10.0, "temperature_max": 30.0,
                  "temp_excursion_status": "Quality Review Required",
                  "risk_labels": {"Normal": "Track Ready", "Expiring Soon": "Service Soon",
                                  "Critical": "Critical", "Expired": "Expired",
                                  "Quality Review Required": "Tech Review"}},
    },
]

USERS = [
    ("admin", "admin123", "admin", "admin@smartmed.local"),
    ("manager", "manager123", "store_manager", "manager@smartmed.local"),
    ("viewer", "viewer123", "viewer", "viewer@smartmed.local"),
]


class Command(BaseCommand):
    help = "Seed industries, users, storage units and Dolo 650 Batch 1620 example data."

    def handle(self, *args, **options):
        created_any = False
        # Users + RBAC
        for username, password, role, email in USERS:
            user, created = User.objects.get_or_create(username=username, defaults={"email": email})
            if created:
                user.set_password(password)
                user.is_staff = role == "admin"
                user.is_superuser = role == "admin"
                user.save()
            UserProfile.objects.update_or_create(user=user, defaults={"role": role})

        # Industries
        active = IndustryConfig.objects.filter(is_active=True).first()
        for cfg in INDUSTRIES:
            ind, created = IndustryConfig.objects.update_or_create(
                code=cfg["code"],
                defaults={
                    "name": cfg["name"], "description": cfg["description"],
                    "labels": cfg["labels"], "rules": cfg["rules"],
                },
            )
            if created:
                created_any = True
        if active is None:
            IndustryConfig.objects.filter(code="pharma").update(is_active=True)
        pharma = IndustryConfig.objects.get(code="pharma")

        # Storage units (generic, config-driven)
        cold, _ = StorageUnit.objects.update_or_create(
            code="COLD-A", defaults={
                "name": "Cold Room A", "industry": pharma, "storage_type": "refrigerated",
                "location": "Zone 1", "temp_min": 2.0, "temp_max": 8.0, "capacity": 2000,
            })
        ambient, _ = StorageUnit.objects.update_or_create(
            code="AMB-B", defaults={
                "name": "Ambient Store B", "industry": pharma, "storage_type": "ambient",
                "location": "Zone 2", "temp_min": 15.0, "temp_max": 25.0, "capacity": 10000,
            })

        if Batch.objects.filter(batch_no="1620", asset__name__icontains="Dolo").exists():
            if created_any:
                alerting.run_alert_automation()
            self.stdout.write(self.style.SUCCESS("Seed data already present (Dolo 650 Batch 1620 exists)."))
            return

        admin = User.objects.get(username="admin")
        today = date.today()
        dolo = Asset.objects.create(
            name="Dolo 650", code="MED-DOLO650", asset_type="medicine", category="Analgesic / Antipyretic",
            description="Dolo 650 mg Paracetamol tablet strip", unit="tablets", industry=pharma,
            min_stock=100, unit_cost=12.0, lead_time_days=5,
        )
        vaccine = Asset.objects.create(
            name="Vaxigrip Tetra", code="MED-VAX-001", asset_type="medicine", category="Vaccine",
            description="Influenza vaccine, cold chain 2-8 C", unit="vials", industry=pharma,
            min_stock=20, unit_cost=450.0, lead_time_days=10,
        )

        consignment = Consignment.objects.create(
            consignment_no="CN-2026-001", supplier="MedSupply Distributors",
            invoice_no="INV-9001", received_by=admin, industry=pharma,
            notes="Example seeded consignment for Dolo 650 Batch 1620", status="allocated",
        )
        b1620 = Batch.objects.create(
            consignment=consignment, asset=dolo, storage_unit=ambient, batch_no="1620",
            quantity=500, unit="tablets", mfg_date=today - timedelta(days=300),
            expiry_date=today + timedelta(days=20), purchase_cost=9.5, quality_status="pass",
        )
        b1650 = Batch.objects.create(
            consignment=consignment, asset=dolo, storage_unit=ambient, batch_no="1650",
            quantity=800, unit="tablets", mfg_date=today - timedelta(days=60),
            expiry_date=today + timedelta(days=300), purchase_cost=9.5, quality_status="pass",
        )
        expired_cons = Consignment.objects.create(
            consignment_no="CN-2026-002", supplier="MedSupply Distributors",
            invoice_no="INV-9002", received_by=admin, industry=pharma, status="allocated",
        )
        b1610 = Batch.objects.create(
            consignment=expired_cons, asset=dolo, storage_unit=ambient, batch_no="1610",
            quantity=120, unit="tablets", mfg_date=today - timedelta(days=700),
            expiry_date=today - timedelta(days=2), purchase_cost=9.5, quality_status="pass",
        )
        bvac = Batch.objects.create(
            consignment=expired_cons, asset=vaccine, storage_unit=cold, batch_no="VX-77",
            quantity=40, unit="vials", mfg_date=today - timedelta(days=200),
            expiry_date=today + timedelta(days=5), purchase_cost=380.0, quality_status="pass",
        )
        for b in (b1620, b1650, b1610, bvac):
            apply_batch_risk(b, pharma)
        log_action(admin, "SEED", "SeedData", "", "Seeded industries, users, Dolo 650 Batch 1620 example")
        alerting.run_alert_automation()
        self.stdout.write(self.style.SUCCESS(
            "Seeded: industries=%d users=%d storage_units=2 assets=2 batches=4 (Dolo 650 Batch 1620)"
            % (len(INDUSTRIES), len(USERS))
        ))
