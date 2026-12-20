# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""Health check and categories endpoints."""

import time

from fastapi import APIRouter

from app.core.config import settings
from app.core.model import model
from app.schemas.prediction import CategoriesResponse, HealthResponse

router = APIRouter(tags=["system"])

_start_time: float = time.monotonic()


@router.get("/health", response_model=HealthResponse, summary="System health check")
async def health() -> HealthResponse:
    """
    Return the current health status of the API and model.

    Reports whether the model is loaded and how long the service has been running.
    """
    return HealthResponse(
        status="healthy" if model.is_loaded else "degraded",
        model_loaded=model.is_loaded,
        model_version=model.model_version,
        uptime_seconds=round(time.monotonic() - _start_time, 2),
    )


@router.get("/categories", response_model=CategoriesResponse, summary="List supported product categories")
async def categories() -> CategoriesResponse:
    """
    Return the list of MVTec AD product categories supported by the model.
    """
    return CategoriesResponse(
        categories=settings.supported_categories,
        total=len(settings.supported_categories),
    )
