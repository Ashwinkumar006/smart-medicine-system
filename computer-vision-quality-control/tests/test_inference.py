# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""Tests for the POST /predict inference endpoint."""

import io
from unittest.mock import MagicMock, patch, PropertyMock

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.core.model import ModelNotLoadedError
from app.schemas.prediction import BoundingBox, Detection


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_png_bytes(width: int = 128, height: int = 128) -> bytes:
    """Return valid in-memory PNG bytes."""
    img = Image.fromarray(np.full((height, width, 3), 128, dtype=np.uint8), mode="RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _upload_file(data: bytes, filename: str = "test.png", content_type: str = "image/png"):
    return ("file", (filename, io.BytesIO(data), content_type))


@pytest.fixture()
def client():
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


@pytest.fixture()
def mock_model_loaded():
    """Patch model so it appears loaded and returns no detections by default."""
    with patch(
        "app.core.model.QualityControlModel.is_loaded",
        new_callable=PropertyMock,
        return_value=True,
    ), patch(
        "app.core.model.QualityControlModel.predict",
        return_value=[],
    ):
        yield


@pytest.fixture()
def mock_model_with_detection():
    """Patch model to return one scratch detection."""
    detection = Detection(
        defect_type="scratch",
        confidence=0.87,
        bounding_box=BoundingBox(x1=10.0, y1=20.0, x2=100.0, y2=80.0),
    )
    with patch(
        "app.core.model.QualityControlModel.is_loaded",
        new_callable=PropertyMock,
        return_value=True,
    ), patch(
        "app.core.model.QualityControlModel.predict",
        return_value=[detection],
    ):
        yield


# ---------------------------------------------------------------------------
# Happy-path tests
# ---------------------------------------------------------------------------


class TestPredictEndpointHappyPath:
    def test_no_defect_returns_200(self, client, mock_model_loaded):
        png = _make_png_bytes()
        resp = client.post("/predict", files=[_upload_file(png)])
        assert resp.status_code == 200

    def test_no_defect_response_schema(self, client, mock_model_loaded):
        png = _make_png_bytes()
        data = client.post("/predict", files=[_upload_file(png)]).json()
        assert data["defect_detected"] is False
        assert data["confidence"] is None
        assert data["defect_type"] is None
        assert isinstance(data["bounding_boxes"], list)
        assert isinstance(data["processing_time_ms"], float)
        assert "model_version" in data

    def test_defect_detected_response(self, client, mock_model_with_detection):
        png = _make_png_bytes()
        data = client.post("/predict", files=[_upload_file(png)]).json()
        assert data["defect_detected"] is True
        assert data["defect_type"] == "scratch"
        assert data["confidence"] == pytest.approx(0.87, abs=1e-4)
        assert len(data["bounding_boxes"]) == 1
        assert data["bounding_boxes"][0] == [10.0, 20.0, 100.0, 80.0]

    def test_valid_category_accepted(self, client, mock_model_loaded):
        png = _make_png_bytes()
        resp = client.post(
            "/predict",
            files=[_upload_file(png)],
            data={"category": "metal_nut"},
        )
        assert resp.status_code == 200
        assert resp.json()["category"] == "metal_nut"

    def test_category_normalised_to_lowercase(self, client, mock_model_loaded):
        png = _make_png_bytes()
        resp = client.post(
            "/predict",
            files=[_upload_file(png)],
            data={"category": "Bottle"},
        )
        assert resp.status_code == 200
        assert resp.json()["category"] == "bottle"


# ---------------------------------------------------------------------------
# Validation / rejection tests
# ---------------------------------------------------------------------------


class TestPredictEndpointValidation:
    def test_invalid_category_returns_422(self, client, mock_model_loaded):
        png = _make_png_bytes()
        resp = client.post(
            "/predict",
            files=[_upload_file(png)],
            data={"category": "not_a_real_category"},
        )
        assert resp.status_code == 422

    def test_non_image_file_returns_422(self, client, mock_model_loaded):
        resp = client.post(
            "/predict",
            files=[("file", ("evil.txt", io.BytesIO(b"not an image at all"), "text/plain"))],
        )
        assert resp.status_code == 422

    def test_oversized_file_returns_422(self, client, mock_model_loaded):
        # Build a fake PNG header followed by padding to exceed 10 MB
        oversized = b"\x89PNG\r\n\x1a\n" + b"x" * (10 * 1024 * 1024 + 1)
        resp = client.post(
            "/predict",
            files=[("file", ("big.png", io.BytesIO(oversized), "image/png"))],
        )
        assert resp.status_code == 422

    def test_no_file_returns_422(self, client, mock_model_loaded):
        resp = client.post("/predict")
        assert resp.status_code == 422

    def test_empty_file_returns_422(self, client, mock_model_loaded):
        resp = client.post(
            "/predict",
            files=[("file", ("empty.png", io.BytesIO(b""), "image/png"))],
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Model not loaded
# ---------------------------------------------------------------------------


class TestPredictModelNotLoaded:
    def test_returns_503_when_model_not_loaded(self, client):
        with patch(
            "app.core.model.QualityControlModel.is_loaded",
            new_callable=PropertyMock,
            return_value=True,
        ), patch(
            "app.core.model.QualityControlModel.predict",
            side_effect=ModelNotLoadedError("Model not ready"),
        ):
            png = _make_png_bytes()
            resp = client.post("/predict", files=[_upload_file(png)])
        assert resp.status_code == 503


# ---------------------------------------------------------------------------
# Security header checks on inference endpoint
# ---------------------------------------------------------------------------


class TestPredictSecurityHeaders:
    def test_security_headers_on_predict_response(self, client, mock_model_loaded):
        png = _make_png_bytes()
        resp = client.post("/predict", files=[_upload_file(png)])
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("cache-control") == "no-store"
