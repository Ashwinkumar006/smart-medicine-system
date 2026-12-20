"""Focused regression tests for Live Quality / Live Expiry camera endpoints."""
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from .models import (
    Alert,
    Asset,
    AuditLog,
    Batch,
    IndustryConfig,
    LiveQualityEpisode,
    QualityCheck,
    UserProfile,
)


class LiveCameraRegressionTests(TestCase):
    def setUp(self):
        self.industry = IndustryConfig.objects.create(
            name="Pharma", code="pharma-test", is_active=True,
            rules={"expiry_warning_days": 30, "expiry_critical_days": 7},
        )
        self.asset = Asset.objects.create(
            name="Dolo 650", code="T-DOLO", category="strip", industry=self.industry,
        )
        self.batch = Batch.objects.create(
            asset=self.asset, batch_no="T-001", quantity=10,
            expiry_date=date.today() + timedelta(days=365),
        )
        self.users = {}
        for name, role in (("t_admin", "admin"), ("t_manager", "store_manager"), ("t_viewer", "viewer")):
            user = User.objects.create_user(username=name, password="pass12345")
            UserProfile.objects.create(user=user, role=role)
            self.users[role] = user
        self.client = APIClient()

    def auth(self, role):
        self.client.force_authenticate(user=self.users[role])

    def frame(self):
        return SimpleUploadedFile("frame.jpg", b"fake-jpeg-bytes", content_type="image/jpeg")

    def quality_mock(self, status="pass", defect=False, confidence=0.9):
        return {
            "status": status, "confidence": confidence, "latency_ms": 10.0,
            "defect_detected": defect, "defect_type": "crack" if defect else "none",
            "risk": "Quality Review Required" if defect else "Normal",
            "evidence_image": "", "source_repo": "test-cv", "extracted_text": "",
        }

    def expiry_mock(self, expiry_date=None, confidence=0.9, risk="Normal"):
        return {
            "status": "ok" if expiry_date else "review",
            "expiry_date": expiry_date, "confidence": confidence,
            "risk": risk, "evidence_image": "", "source_repo": "test-ocr",
            "parsed_from_batch": False,
        }

    # --- RBAC: viewer 403, manager/admin 200 --------------------------------
    def test_viewer_gets_403_on_all_live_endpoints(self):
        self.auth("viewer")
        with mock.patch("smartmed.clients.call_quality", return_value=self.quality_mock()), \
             mock.patch("smartmed.clients.call_expiry", return_value=self.expiry_mock()):
            self.assertEqual(
                self.client.post("/api/live/quality/", {"file": self.frame(), "batch_id": self.batch.id}, format="multipart").status_code,
                403,
            )
            self.assertEqual(
                self.client.post("/api/live/expiry/", {"file": self.frame(), "batch_id": self.batch.id}, format="multipart").status_code,
                403,
            )
            self.assertEqual(
                self.client.post("/api/live/expiry/commit/", {
                    "batch_id": self.batch.id, "expiry_date": "2027-01-15",
                    "confidence": 0.9, "votes": ["2027-01-15"] * 3,
                }, format="json").status_code,
                403,
            )

    def test_admin_and_manager_get_200_on_live_quality_and_expiry(self):
        with mock.patch("smartmed.clients.call_quality", return_value=self.quality_mock()), \
             mock.patch("smartmed.clients.call_expiry", return_value=self.expiry_mock("2027-01-15")):
            for role in ("admin", "store_manager"):
                self.auth(role)
                rq = self.client.post(
                    "/api/live/quality/", {"file": self.frame(), "batch_id": self.batch.id}, format="multipart",
                )
                re = self.client.post(
                    "/api/live/expiry/", {"file": self.frame(), "batch_id": self.batch.id}, format="multipart",
                )
                self.assertEqual(rq.status_code, 200, role)
                self.assertEqual(re.status_code, 200, role)
                self.assertEqual(rq.json()["label"], "PASS")
                self.assertEqual(re.json()["expiry_date"], "2027-01-15")

    # --- Live Quality endpoint + continuous defect protection ---------------
    def test_live_quality_defect_logs_once_per_continuous_defect(self):
        self.auth("admin")
        with mock.patch("smartmed.clients.call_quality", return_value=self.quality_mock("defect", True, 0.92)):
            first = self.client.post(
                "/api/live/quality/",
                {"file": self.frame(), "batch_id": self.batch.id, "stream_id": "s1"}, format="multipart",
            ).json()
            second = self.client.post(
                "/api/live/quality/",
                {"file": self.frame(), "batch_id": self.batch.id, "stream_id": "s1"}, format="multipart",
            ).json()
            third = self.client.post(
                "/api/live/quality/",
                {"file": self.frame(), "batch_id": self.batch.id, "stream_id": "s1"}, format="multipart",
            ).json()
        self.assertEqual(first["label"], "DEFECT")
        self.assertTrue(first["logged"])
        self.assertFalse(second["logged"])
        self.assertFalse(third["logged"])
        self.assertIsNone(second["quality_check_id"])
        self.assertEqual(QualityCheck.objects.filter(batch=self.batch, check_type="quality").count(), 1)
        self.assertEqual(Alert.objects.filter(batch=self.batch, alert_type="quality").count(), 1)
        self.assertEqual(LiveQualityEpisode.objects.get(batch=self.batch, stream_id="s1").defect_active, True)

    def test_live_quality_pass_clears_episode_then_new_defect_logs(self):
        self.auth("admin")
        with mock.patch("smartmed.clients.call_quality", return_value=self.quality_mock("defect", True, 0.9)):
            self.assertTrue(self.client.post(
                "/api/live/quality/",
                {"file": self.frame(), "batch_id": self.batch.id, "stream_id": "s2"}, format="multipart",
            ).json()["logged"])
        with mock.patch("smartmed.clients.call_quality", return_value=self.quality_mock("pass", False, 0.95)):
            cleared = self.client.post(
                "/api/live/quality/",
                {"file": self.frame(), "batch_id": self.batch.id, "stream_id": "s2"}, format="multipart",
            ).json()
        self.assertEqual(cleared["label"], "PASS")
        self.assertFalse(LiveQualityEpisode.objects.get(batch=self.batch, stream_id="s2").defect_active)
        with mock.patch("smartmed.clients.call_quality", return_value=self.quality_mock("defect", True, 0.91)):
            again = self.client.post(
                "/api/live/quality/",
                {"file": self.frame(), "batch_id": self.batch.id, "stream_id": "s2"}, format="multipart",
            ).json()
        self.assertTrue(again["logged"])
        self.assertEqual(QualityCheck.objects.filter(batch=self.batch, check_type="quality").count(), 2)
        # Alert dedupe keeps a single quality alert for the batch.
        self.assertEqual(Alert.objects.filter(batch=self.batch, alert_type="quality").count(), 1)

    def test_live_quality_empty_or_non_defect_does_not_log(self):
        self.auth("admin")
        with mock.patch("smartmed.clients.call_quality", return_value=self.quality_mock("review", False, 0.4)):
            res = self.client.post(
                "/api/live/quality/", {"file": self.frame(), "batch_id": self.batch.id}, format="multipart",
            ).json()
        self.assertEqual(res["label"], "REVIEW")
        self.assertFalse(res["logged"])
        self.assertEqual(QualityCheck.objects.count(), 0)

    # --- Live Expiry endpoint: date, days, risk, blank frame no fallback ----
    def test_live_expiry_returns_ocr_date_days_risk(self):
        self.auth("admin")
        target = date.today() + timedelta(days=20)
        with mock.patch("smartmed.clients.call_expiry", return_value=self.expiry_mock(target.isoformat(), 0.94, "Expiring Soon")):
            res = self.client.post(
                "/api/live/expiry/", {"file": self.frame(), "batch_id": self.batch.id}, format="multipart",
            ).json()
        self.assertEqual(res["expiry_date"], target.isoformat())
        self.assertEqual(res["days_until_expiry"], 20)
        self.assertEqual(res["risk"], "Expiring Soon")
        self.assertFalse(res["parsed_from_batch"])
        # Frame scan never updates the batch by itself.
        self.batch.refresh_from_db()
        self.assertNotEqual(self.batch.expiry_date, target)

    def test_live_expiry_empty_frame_no_date_no_batch_fallback(self):
        self.auth("admin")
        with mock.patch("smartmed.clients.call_expiry", return_value=self.expiry_mock(None, 0.12, "Normal")):
            res = self.client.post(
                "/api/live/expiry/", {"file": self.frame(), "batch_id": self.batch.id}, format="multipart",
            ).json()
        self.assertIsNone(res["expiry_date"])
        self.assertIsNone(res["days_until_expiry"])
        self.assertEqual(res["risk"], "Quality Review Required")
        self.assertFalse(res["parsed_from_batch"])
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.expiry_date, date.today() + timedelta(days=365))

    # --- 3-frame vote commit once only, no duplicate alert ------------------
    def test_commit_once_only_and_no_duplicate_alert_or_check(self):
        self.auth("admin")
        target = date.today() + timedelta(days=20)
        payload = {
            "batch_id": self.batch.id,
            "expiry_date": target.isoformat(),
            "confidence": 0.93,
            "votes": [target.isoformat()] * 3,
            "commit_token": "commit-test-1",
        }
        first = self.client.post("/api/live/expiry/commit/", payload, format="json")
        self.assertEqual(first.status_code, 201)
        data = first.json()
        self.assertFalse(data["already_committed"])
        self.assertEqual(data["batch"]["expiry_date"], target.isoformat())
        self.assertTrue(len(data["alerts"]) >= 1)
        alerts_after_first = Alert.objects.count()
        checks_after_first = QualityCheck.objects.filter(batch=self.batch, check_type="expiry").count()
        audits_after_first = AuditLog.objects.filter(action="LIVE_EXPIRY_COMMIT", object_id=str(self.batch.id)).count()
        self.assertEqual(checks_after_first, 1)
        self.assertEqual(audits_after_first, 1)

        second = self.client.post("/api/live/expiry/commit/", payload, format="json")
        self.assertIn(second.status_code, (200, 201))
        self.assertTrue(second.json()["already_committed"])
        self.assertEqual(second.json()["alerts"], [])
        self.assertEqual(second.json()["alerts_created"], [])
        self.assertEqual(QualityCheck.objects.filter(batch=self.batch, check_type="expiry").count(), 1)
        self.assertEqual(Alert.objects.count(), alerts_after_first)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.expiry_date, target)
        self.assertEqual(
            AuditLog.objects.filter(action="LIVE_EXPIRY_COMMIT", object_id=str(self.batch.id)).count(),
            audits_after_first,
        )

    def test_commit_refreshes_existing_expiry_alert_without_duplicate(self):
        self.auth("admin")
        target = date.today() + timedelta(days=20)
        existing = Alert.objects.create(
            batch=self.batch, alert_type="expiry_30", severity="warning",
            message=f"EXPIRING SOON: old date ({(date.today() + timedelta(days=200)).isoformat()}).",
            dedupe_key=f"expiry_30:b{self.batch.id}",
        )
        res = self.client.post("/api/live/expiry/commit/", {
            "batch_id": self.batch.id, "expiry_date": target.isoformat(),
            "confidence": 0.9, "votes": [target.isoformat()] * 3,
        }, format="json")
        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual(body["alerts_created"], [])
        self.assertEqual(Alert.objects.filter(batch=self.batch, alert_type="expiry_30").count(), 1)
        existing.refresh_from_db()
        self.assertIn(target.isoformat(), existing.message)
        self.assertEqual([a["id"] for a in body["alerts"]], [existing.id])

    def test_commit_requires_date_and_valid_batch(self):
        self.auth("admin")
        r = self.client.post("/api/live/expiry/commit/", {"batch_id": self.batch.id}, format="json")
        self.assertEqual(r.status_code, 400)
        r2 = self.client.post("/api/live/expiry/commit/", {"batch_id": 999999, "expiry_date": "2027-01-15"}, format="json")
        self.assertEqual(r2.status_code, 400)
