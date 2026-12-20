# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""Application configuration loaded from environment variables."""

from pathlib import Path
from pydantic_settings import BaseSettings
from pydantic import Field


BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    """All runtime configuration for the quality control API."""

    # Application
    app_name: str = "Computer Vision Quality Control"
    app_version: str = "1.0.0"
    debug: bool = False

    # Server
    host: str = "0.0.0.0"
    port: int = 8007

    # Model
    model_path: Path = BASE_DIR / "models" / "yolov8n-mvtec-v1.pt"
    model_version: str = "yolov8n-mvtec-v1"
    model_confidence_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    model_iou_threshold: float = Field(default=0.45, ge=0.0, le=1.0)
    model_input_size: int = 640

    # Image preprocessing
    image_max_size_bytes: int = 10 * 1024 * 1024  # 10 MB
    image_min_dimension: int = 32
    image_max_dimension: int = 4096
    preprocess_denoise: bool = True
    preprocess_enhance_contrast: bool = True

    # Rate limiting
    rate_limit_predict: str = "10/minute"
    rate_limit_read: str = "60/minute"

    # Allowed image MIME types (validated by content, not extension)
    allowed_mime_types: list[str] = ["image/jpeg", "image/png", "image/bmp", "image/webp"]

    # MVTec AD supported categories
    supported_categories: list[str] = [
        "bottle",
        "cable",
        "capsule",
        "carpet",
        "grid",
        "hazelnut",
        "leather",
        "metal_nut",
        "pill",
        "screw",
        "tile",
        "toothbrush",
        "transistor",
        "wood",
        "zipper",
    ]

    # Defect class names used in YOLO training
    defect_class_names: list[str] = [
        "bent",
        "broken",
        "color",
        "contamination",
        "crack",
        "cut",
        "defect",
        "faulty",
        "hole",
        "missing",
        "poke",
        "print",
        "scratch",
        "squeeze",
        "thread",
    ]

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
