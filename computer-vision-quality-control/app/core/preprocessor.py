# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""OpenCV-based image preprocessing pipeline for defect detection inference."""

import io
import imghdr
import logging
from typing import Optional

import cv2
import numpy as np
from PIL import Image

from app.core.config import settings

logger = logging.getLogger(__name__)


# Mapping from imghdr type strings to MIME types
_IMGHDR_TO_MIME: dict[str, str] = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "bmp": "image/bmp",
    "webp": "image/webp",
}


def validate_image_bytes(data: bytes) -> str:
    """
    Validate raw image bytes by inspecting their content (magic bytes).

    Returns the detected MIME type on success.
    Raises ValueError for invalid or disallowed image types.
    """
    if len(data) > settings.image_max_size_bytes:
        raise ValueError(
            f"Image exceeds maximum allowed size of "
            f"{settings.image_max_size_bytes // (1024 * 1024)} MB"
        )

    if len(data) < 8:
        raise ValueError("File is too small to be a valid image")

    # Use imghdr to detect type from content, not extension
    detected = imghdr.what(None, h=data)
    mime = _IMGHDR_TO_MIME.get(detected or "", "")

    if mime not in settings.allowed_mime_types:
        raise ValueError(
            f"Unsupported image type '{detected}'. "
            f"Allowed types: {', '.join(settings.allowed_mime_types)}"
        )

    return mime


def decode_image(data: bytes) -> np.ndarray:
    """
    Decode raw image bytes to a BGR NumPy array suitable for OpenCV.

    Uses Pillow for decoding to avoid OpenCV's direct file-path coupling,
    then converts to BGR for downstream OpenCV operations.

    Raises ValueError if the image cannot be decoded or dimensions are out of range.
    """
    try:
        pil_image = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception as exc:
        raise ValueError(f"Could not decode image: {exc}") from exc

    height, width = pil_image.height, pil_image.width

    if width < settings.image_min_dimension or height < settings.image_min_dimension:
        raise ValueError(
            f"Image dimensions {width}x{height} are below minimum "
            f"{settings.image_min_dimension}px on each side"
        )

    if width > settings.image_max_dimension or height > settings.image_max_dimension:
        raise ValueError(
            f"Image dimensions {width}x{height} exceed maximum "
            f"{settings.image_max_dimension}px on each side"
        )

    # PIL RGB → NumPy → BGR for OpenCV
    rgb_array = np.array(pil_image, dtype=np.uint8)
    bgr_array = cv2.cvtColor(rgb_array, cv2.COLOR_RGB2BGR)
    return bgr_array


def resize_for_model(image: np.ndarray, target_size: int) -> np.ndarray:
    """
    Resize image to a square of target_size × target_size using letterboxing.

    Letterboxing preserves the original aspect ratio by padding with grey (114, 114, 114),
    which matches the Ultralytics YOLOv8 preprocessing convention.

    Args:
        image: BGR NumPy array (H, W, 3).
        target_size: Output square dimension in pixels.

    Returns:
        Letterboxed BGR array of shape (target_size, target_size, 3).
    """
    h, w = image.shape[:2]
    scale = min(target_size / w, target_size / h)
    new_w = int(round(w * scale))
    new_h = int(round(h * scale))

    resized = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_LINEAR)

    canvas = np.full((target_size, target_size, 3), 114, dtype=np.uint8)
    pad_top = (target_size - new_h) // 2
    pad_left = (target_size - new_w) // 2
    canvas[pad_top : pad_top + new_h, pad_left : pad_left + new_w] = resized
    return canvas


def denoise(image: np.ndarray) -> np.ndarray:
    """
    Apply fast non-local means denoising to reduce sensor noise.

    Uses conservative parameters (h=5) to suppress noise while preserving
    fine surface texture critical for defect detection.

    Args:
        image: BGR NumPy array.

    Returns:
        Denoised BGR NumPy array.
    """
    return cv2.fastNlMeansDenoisingColored(image, None, h=5, hColor=5, templateWindowSize=7, searchWindowSize=21)


def enhance_contrast(image: np.ndarray) -> np.ndarray:
    """
    Enhance image contrast using CLAHE on the luminance channel (L*a*b* space).

    CLAHE (Contrast Limited Adaptive Histogram Equalization) improves visibility
    of subtle surface defects without over-amplifying uniform regions.

    Args:
        image: BGR NumPy array.

    Returns:
        Contrast-enhanced BGR NumPy array.
    """
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    l_channel, a_channel, b_channel = cv2.split(lab)

    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_enhanced = clahe.apply(l_channel)

    enhanced_lab = cv2.merge([l_enhanced, a_channel, b_channel])
    return cv2.cvtColor(enhanced_lab, cv2.COLOR_LAB2BGR)


def preprocess(
    image_bytes: bytes,
    *,
    target_size: Optional[int] = None,
    apply_denoise: Optional[bool] = None,
    apply_contrast: Optional[bool] = None,
) -> tuple[np.ndarray, str]:
    """
    Full preprocessing pipeline: validate → decode → denoise → enhance → resize.

    Args:
        image_bytes: Raw bytes from an uploaded image file.
        target_size: Override the model input size from config.
        apply_denoise: Override the denoising flag from config.
        apply_contrast: Override the contrast enhancement flag from config.

    Returns:
        A tuple of (preprocessed BGR array, detected MIME type string).

    Raises:
        ValueError: If validation, decoding, or dimension checks fail.
    """
    size = target_size if target_size is not None else settings.model_input_size
    do_denoise = apply_denoise if apply_denoise is not None else settings.preprocess_denoise
    do_contrast = apply_contrast if apply_contrast is not None else settings.preprocess_enhance_contrast

    mime = validate_image_bytes(image_bytes)
    image = decode_image(image_bytes)

    if do_denoise:
        image = denoise(image)

    if do_contrast:
        image = enhance_contrast(image)

    image = resize_for_model(image, size)

    return image, mime
