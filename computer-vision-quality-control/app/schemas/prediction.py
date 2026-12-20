# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""Pydantic request and response schemas for the prediction API."""

from typing import Optional
from pydantic import BaseModel, Field, field_validator


class BoundingBox(BaseModel):
    """A single bounding box in [x1, y1, x2, y2] pixel coordinates."""

    x1: float = Field(..., ge=0.0, description="Left edge pixel coordinate")
    y1: float = Field(..., ge=0.0, description="Top edge pixel coordinate")
    x2: float = Field(..., ge=0.0, description="Right edge pixel coordinate")
    y2: float = Field(..., ge=0.0, description="Bottom edge pixel coordinate")

    @field_validator("x2")
    @classmethod
    def x2_must_exceed_x1(cls, v: float, info) -> float:
        """Ensure x2 is strictly greater than x1."""
        if "x1" in info.data and v <= info.data["x1"]:
            raise ValueError("x2 must be greater than x1")
        return v

    @field_validator("y2")
    @classmethod
    def y2_must_exceed_y1(cls, v: float, info) -> float:
        """Ensure y2 is strictly greater than y1."""
        if "y1" in info.data and v <= info.data["y1"]:
            raise ValueError("y2 must be greater than y1")
        return v


class Detection(BaseModel):
    """A single detected defect with its associated metadata."""

    defect_type: str = Field(..., description="Defect class label (e.g. 'scratch', 'crack')")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Detection confidence score 0–1")
    bounding_box: BoundingBox = Field(..., description="Bounding box in pixel coordinates")


class PredictionResponse(BaseModel):
    """Full response returned by the /predict endpoint."""

    defect_detected: bool = Field(..., description="True if at least one defect was found")
    defect_type: Optional[str] = Field(
        None, description="Primary defect type (highest-confidence detection)"
    )
    confidence: Optional[float] = Field(
        None, ge=0.0, le=1.0, description="Confidence of the primary detection"
    )
    bounding_boxes: list[list[float]] = Field(
        default_factory=list,
        description="List of bounding boxes [[x1, y1, x2, y2], ...] in pixel coordinates",
    )
    detections: list[Detection] = Field(
        default_factory=list, description="All individual detections with per-box metadata"
    )
    category: Optional[str] = Field(None, description="Product category submitted by the caller")
    processing_time_ms: float = Field(..., ge=0.0, description="End-to-end processing time in ms")
    model_version: str = Field(..., description="Model identifier used for this inference")


class HealthResponse(BaseModel):
    """Response returned by the /health endpoint."""

    status: str = Field(..., description="'healthy' or 'degraded'")
    model_loaded: bool = Field(..., description="Whether the model is loaded and ready")
    model_version: str = Field(..., description="Model identifier currently in memory")
    uptime_seconds: float = Field(..., ge=0.0, description="Seconds since the application started")


class CategoriesResponse(BaseModel):
    """Response returned by the /categories endpoint."""

    categories: list[str] = Field(..., description="Supported MVTec AD product categories")
    total: int = Field(..., ge=0, description="Number of supported categories")
