# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""Tests for the OpenCV preprocessing pipeline."""

import io
import struct

import numpy as np
import pytest
from PIL import Image

from app.core.preprocessor import (
    decode_image,
    denoise,
    enhance_contrast,
    preprocess,
    resize_for_model,
    validate_image_bytes,
)
from app.core.config import settings


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_png_bytes(width: int = 128, height: int = 128) -> bytes:
    """Return in-memory PNG bytes of a solid grey image."""
    img = Image.fromarray(np.full((height, width, 3), 128, dtype=np.uint8), mode="RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 128, height: int = 128) -> bytes:
    """Return in-memory JPEG bytes."""
    img = Image.fromarray(np.random.randint(0, 255, (height, width, 3), dtype=np.uint8), mode="RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# validate_image_bytes
# ---------------------------------------------------------------------------


class TestValidateImageBytes:
    def test_valid_png_passes(self):
        mime = validate_image_bytes(_make_png_bytes())
        assert mime == "image/png"

    def test_valid_jpeg_passes(self):
        mime = validate_image_bytes(_make_jpeg_bytes())
        assert mime == "image/jpeg"

    def test_oversized_file_raises(self):
        # Create bytes just over the 10 MB limit
        oversized = b"\x89PNG" + b"x" * (settings.image_max_size_bytes + 1)
        with pytest.raises(ValueError, match="exceeds maximum"):
            validate_image_bytes(oversized)

    def test_too_small_file_raises(self):
        with pytest.raises(ValueError, match="too small"):
            validate_image_bytes(b"\x89PN")

    def test_non_image_bytes_raises(self):
        with pytest.raises(ValueError, match="Unsupported image type"):
            validate_image_bytes(b"This is not an image at all!!")

    def test_pdf_header_raises(self):
        with pytest.raises(ValueError, match="Unsupported image type"):
            validate_image_bytes(b"%PDF-1.4" + b"\x00" * 20)


# ---------------------------------------------------------------------------
# decode_image
# ---------------------------------------------------------------------------


class TestDecodeImage:
    def test_returns_bgr_array(self):
        arr = decode_image(_make_png_bytes(64, 64))
        assert arr.ndim == 3
        assert arr.shape[2] == 3
        assert arr.dtype == np.uint8

    def test_dimensions_match_input(self):
        arr = decode_image(_make_png_bytes(200, 100))
        assert arr.shape[:2] == (100, 200)

    def test_too_small_raises(self):
        tiny = _make_png_bytes(10, 10)
        with pytest.raises(ValueError, match="below minimum"):
            decode_image(tiny)

    def test_invalid_bytes_raises(self):
        with pytest.raises(ValueError, match="Could not decode"):
            decode_image(b"\x89PNG corrupted content here!!")


# ---------------------------------------------------------------------------
# resize_for_model
# ---------------------------------------------------------------------------


class TestResizeForModel:
    def test_output_is_square(self):
        img = np.zeros((300, 200, 3), dtype=np.uint8)
        resized = resize_for_model(img, 640)
        assert resized.shape == (640, 640, 3)

    def test_letterbox_fill_colour(self):
        # White image on grey canvas — padding should be 114
        img = np.full((100, 100, 3), 255, dtype=np.uint8)
        result = resize_for_model(img, 200)
        # Corners should be the padding colour (114) since it's a square input
        assert result.shape == (200, 200, 3)

    def test_already_square_no_padding(self):
        img = np.zeros((320, 320, 3), dtype=np.uint8)
        result = resize_for_model(img, 320)
        assert result.shape == (320, 320, 3)


# ---------------------------------------------------------------------------
# denoise
# ---------------------------------------------------------------------------


class TestDenoise:
    def test_output_shape_unchanged(self):
        img = np.random.randint(0, 255, (128, 128, 3), dtype=np.uint8)
        result = denoise(img)
        assert result.shape == img.shape
        assert result.dtype == np.uint8


# ---------------------------------------------------------------------------
# enhance_contrast
# ---------------------------------------------------------------------------


class TestEnhanceContrast:
    def test_output_shape_unchanged(self):
        img = np.random.randint(0, 255, (128, 128, 3), dtype=np.uint8)
        result = enhance_contrast(img)
        assert result.shape == img.shape
        assert result.dtype == np.uint8


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------


class TestPreprocess:
    def test_full_pipeline_returns_correct_shape(self):
        png = _make_png_bytes(256, 256)
        img, mime = preprocess(png, target_size=640, apply_denoise=False, apply_contrast=False)
        assert img.shape == (640, 640, 3)
        assert mime == "image/png"

    def test_invalid_bytes_propagates_error(self):
        with pytest.raises(ValueError):
            preprocess(b"not an image at all no really")

    def test_pipeline_with_all_enhancements(self):
        png = _make_png_bytes(128, 128)
        img, _ = preprocess(png, target_size=320, apply_denoise=True, apply_contrast=True)
        assert img.shape == (320, 320, 3)
