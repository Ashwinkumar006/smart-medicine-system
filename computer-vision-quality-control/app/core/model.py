# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""YOLOv8 model loading, management, and inference."""

import logging
import time
from pathlib import Path
from typing import Optional

import numpy as np

from app.core.config import settings
from app.schemas.prediction import Detection, BoundingBox

logger = logging.getLogger(__name__)


class ModelNotLoadedError(RuntimeError):
    """Raised when inference is attempted before the model has been loaded."""


class QualityControlModel:
    """
    Wrapper around a YOLOv8 model for manufacturing defect detection.

    Handles lazy loading, graceful degradation when weights are absent,
    and structured inference output.
    """

    def __init__(self) -> None:
        self._model = None
        self._loaded: bool = False
        self._model_version: str = settings.model_version

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def load(self, model_path: Optional[Path] = None) -> None:
        """
        Load YOLOv8 weights from disk.

        Falls back to the YOLOv8n COCO pretrained checkpoint when the
        fine-tuned MVTec weights are not yet available. This ensures the
        API starts up cleanly in development and CI environments.

        Args:
            model_path: Path to the .pt weights file. Defaults to config value.

        Raises:
            RuntimeError: If neither the custom weights nor the fallback can be loaded.
        """
        from ultralytics import YOLO  # imported here to keep startup fast when unused

        path = model_path or settings.model_path

        if Path(path).exists():
            logger.info("Loading fine-tuned weights from %s", path)
            self._model = YOLO(str(path))
            self._model_version = settings.model_version
        else:
            logger.warning(
                "Custom weights not found at %s — falling back to YOLOv8n pretrained.", path
            )
            try:
                self._model = YOLO("yolov8n.pt")
                self._model_version = "yolov8n-pretrained-fallback"
            except Exception as exc:
                raise RuntimeError(
                    "Could not load any model weights. "
                    "Run scripts/train.py or place weights at models/yolov8n-mvtec-v1.pt. "
                    f"Underlying error: {exc}"
                ) from exc

        self._loaded = True
        logger.info("Model ready — version: %s", self._model_version)

    def unload(self) -> None:
        """Release model from memory."""
        self._model = None
        self._loaded = False
        logger.info("Model unloaded.")

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def is_loaded(self) -> bool:
        """True if the model has been successfully loaded."""
        return self._loaded

    @property
    def model_version(self) -> str:
        """Identifier string for the currently loaded model."""
        return self._model_version

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------

    def predict(
        self,
        image: np.ndarray,
        confidence_threshold: Optional[float] = None,
        iou_threshold: Optional[float] = None,
    ) -> list[Detection]:
        """
        Run defect detection on a preprocessed BGR image array.

        Args:
            image: Preprocessed BGR NumPy array (H, W, 3).
            confidence_threshold: Minimum confidence to include a detection.
                                  Defaults to the configured value.
            iou_threshold: IoU threshold for NMS. Defaults to the configured value.

        Returns:
            List of Detection objects sorted by confidence (descending).

        Raises:
            ModelNotLoadedError: If called before load().
            ValueError: If the image array is invalid.
        """
        if not self._loaded or self._model is None:
            raise ModelNotLoadedError(
                "Model is not loaded. The API is starting up or weights are missing. "
                "Check GET /health for current status."
            )

        if image is None or image.ndim != 3 or image.shape[2] != 3:
            raise ValueError("Image must be a 3-channel (H, W, 3) BGR NumPy array.")

        conf = confidence_threshold if confidence_threshold is not None else settings.model_confidence_threshold
        iou = iou_threshold if iou_threshold is not None else settings.model_iou_threshold

        results = self._model.predict(
            source=image,
            conf=conf,
            iou=iou,
            verbose=False,
        )

        detections: list[Detection] = []

        if not results:
            return detections

        result = results[0]
        if result.boxes is None or len(result.boxes) == 0:
            return detections

        boxes_xyxy = result.boxes.xyxy.cpu().numpy()
        confidences = result.boxes.conf.cpu().numpy()
        class_ids = result.boxes.cls.cpu().numpy().astype(int)

        # Resolve class names — use model's own names if available
        names: dict[int, str] = result.names if result.names else {}

        for box, conf_score, cls_id in zip(boxes_xyxy, confidences, class_ids):
            x1, y1, x2, y2 = float(box[0]), float(box[1]), float(box[2]), float(box[3])

            # Ensure valid box (positive area)
            if x2 <= x1 or y2 <= y1:
                continue

            label = names.get(cls_id, settings.defect_class_names[min(cls_id, len(settings.defect_class_names) - 1)])

            detections.append(
                Detection(
                    defect_type=label,
                    confidence=round(float(conf_score), 4),
                    bounding_box=BoundingBox(x1=x1, y1=y1, x2=x2, y2=y2),
                )
            )

        detections.sort(key=lambda d: d.confidence, reverse=True)
        return detections


# Module-level singleton — shared across the FastAPI app lifecycle
model = QualityControlModel()
