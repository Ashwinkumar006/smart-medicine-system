# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""Tests for the /health and /categories endpoints."""

import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, PropertyMock

from app.main import app
from app.core.config import settings


@pytest.fixture()
def client():
    """Synchronous test client with lifespan disabled (no model load)."""
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


class TestHealthEndpoint:
    """Tests for GET /health."""

    def test_health_returns_200(self, client):
        response = client.get("/health")
        assert response.status_code == 200

    def test_health_schema(self, client):
        data = client.get("/health").json()
        assert "status" in data
        assert "model_loaded" in data
        assert "model_version" in data
        assert "uptime_seconds" in data

    def test_uptime_is_non_negative(self, client):
        data = client.get("/health").json()
        assert data["uptime_seconds"] >= 0.0

    def test_health_status_healthy_when_model_loaded(self, client):
        with patch(
            "app.core.model.QualityControlModel.is_loaded",
            new_callable=PropertyMock,
            return_value=True,
        ):
            data = client.get("/health").json()
        assert data["status"] == "healthy"
        assert data["model_loaded"] is True

    def test_health_status_degraded_when_model_not_loaded(self, client):
        with patch(
            "app.core.model.QualityControlModel.is_loaded",
            new_callable=PropertyMock,
            return_value=False,
        ):
            data = client.get("/health").json()
        assert data["status"] == "degraded"
        assert data["model_loaded"] is False

    def test_security_headers_present(self, client):
        response = client.get("/health")
        assert response.headers.get("x-content-type-options") == "nosniff"
        assert response.headers.get("x-frame-options") == "DENY"
        assert response.headers.get("cache-control") == "no-store"


class TestCategoriesEndpoint:
    """Tests for GET /categories."""

    def test_categories_returns_200(self, client):
        response = client.get("/categories")
        assert response.status_code == 200

    def test_categories_schema(self, client):
        data = client.get("/categories").json()
        assert "categories" in data
        assert "total" in data

    def test_all_mvtec_categories_present(self, client):
        data = client.get("/categories").json()
        for cat in settings.supported_categories:
            assert cat in data["categories"], f"Missing category: {cat}"

    def test_total_matches_list_length(self, client):
        data = client.get("/categories").json()
        assert data["total"] == len(data["categories"])

    def test_exactly_15_categories(self, client):
        data = client.get("/categories").json()
        assert data["total"] == 15
