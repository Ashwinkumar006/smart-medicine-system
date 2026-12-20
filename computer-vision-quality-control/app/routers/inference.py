# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""Inference endpoint — accepts image uploads and returns defect detection results."""

import logging
import time
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status

from app.core.config import settings
from app.core.model import ModelNotLoadedError, model
from app.core.preprocessor import preprocess
from app.schemas.prediction import PredictionResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["inference"])

_MAX_FILENAME_LENGTH = 255


@router.post(
    "/predict",
    response_model=PredictionResponse,
    status_code=status.HTTP_200_OK,
    summary="Detect defects in an uploaded image",
)
async def predict(
    request: Request,
    file: UploadFile = File(..., description="Image file to inspect (JPEG, PNG, BMP, WebP)"),
    category: Optional[str] = Form(
        None, description="Product category hint (e.g. 'bottle', 'metal_nut')"
    ),
) -> PredictionResponse:
    """
    Analyse an uploaded product image for manufacturing defects.

    - Validates file type by inspecting content bytes (not extension).
    - Validates file size (max 10 MB).
    - Validates optional category against the supported list.
    - Runs the OpenCV preprocessing pipeline.
    - Runs YOLOv8 inference and returns structured results.
    """
    wall_start = time.monotonic()

    # --- Category validation ---
    if category is not None:
        # Strip and normalise input
        category = category.strip().lower()[:64]
        if category not in settings.supported_categories:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Unsupported category '{category}'. "
                    f"Allowed: {', '.join(settings.supported_categories)}"
                ),
            )

    # --- File safety checks ---
    if file.filename and len(file.filename) > _MAX_FILENAME_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Filename exceeds maximum allowed length.",
        )

    # Read the entire upload into memory (bounded by validate_image_bytes)
    try:
        image_bytes = await file.read()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not read uploaded file.",
        )

    # --- Preprocessing (validates bytes, decodes, enhances, resizes) ---
    try:
        preprocessed_image, _ = preprocess(image_bytes)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )

    # --- Inference ---
    try:
        detections = model.predict(preprocessed_image)
    except ModelNotLoadedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )
    except Exception:
        logger.exception("Unexpected error during model inference")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal error occurred during inference. Please try again.",
        )

    processing_ms = round((time.monotonic() - wall_start) * 1000, 2)

    defect_detected = len(detections) > 0
    primary = detections[0] if defect_detected else None

    bounding_boxes = [
        [d.bounding_box.x1, d.bounding_box.y1, d.bounding_box.x2, d.bounding_box.y2]
        for d in detections
    ]

    return PredictionResponse(
        defect_detected=defect_detected,
        defect_type=primary.defect_type if primary else None,
        confidence=primary.confidence if primary else None,
        bounding_boxes=bounding_boxes,
        detections=detections,
        category=category,
        processing_time_ms=processing_ms,
        model_version=model.model_version,
    )
