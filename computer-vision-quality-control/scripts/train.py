# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""
Fine-tune YOLOv8 on the MVTec AD dataset for manufacturing defect detection.

Assumes the dataset has been prepared by scripts/download_dataset.py.

Usage:
    python scripts/train.py [options]

Examples:
    # Quick smoke test (5 epochs, small batch)
    python scripts/train.py --epochs 5 --batch 4

    # Full training run
    python scripts/train.py --epochs 100 --batch 16 --imgsz 640
"""

import argparse
import logging
import sys
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Repository root — resolved relative to this script's location
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = REPO_ROOT / "models"
DATA_DIR = REPO_ROOT / "data"


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    """Parse training configuration from the command line."""
    parser = argparse.ArgumentParser(
        description="Fine-tune YOLOv8 on MVTec AD for defect detection."
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=DATA_DIR / "mvtec" / "yolo" / "dataset.yaml",
        help="Path to YOLO dataset.yaml (default: data/mvtec/yolo/dataset.yaml)",
    )
    parser.add_argument(
        "--weights",
        type=str,
        default="yolov8n.pt",
        help="Starting weights — pretrained model name or path to .pt file (default: yolov8n.pt)",
    )
    parser.add_argument(
        "--epochs",
        type=int,
        default=100,
        help="Number of training epochs (default: 100)",
    )
    parser.add_argument(
        "--batch",
        type=int,
        default=16,
        help="Batch size — reduce if VRAM is limited (default: 16)",
    )
    parser.add_argument(
        "--imgsz",
        type=int,
        default=640,
        help="Training image size in pixels (default: 640)",
    )
    parser.add_argument(
        "--device",
        type=str,
        default="",
        help="Device: '' for auto, '0' for GPU 0, 'cpu' for CPU (default: auto)",
    )
    parser.add_argument(
        "--patience",
        type=int,
        default=20,
        help="Early stopping patience in epochs (default: 20)",
    )
    parser.add_argument(
        "--output-name",
        type=str,
        default="yolov8n-mvtec-v1",
        help="Output model name saved to models/ (default: yolov8n-mvtec-v1)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for reproducibility (default: 42)",
    )
    return parser.parse_args()


# ---------------------------------------------------------------------------
# Training
# ---------------------------------------------------------------------------


def validate_args(args: argparse.Namespace) -> None:
    """Validate parsed arguments before training starts."""
    if not args.data.exists():
        raise FileNotFoundError(
            f"Dataset YAML not found at {args.data}.\n"
            "Run scripts/download_dataset.py first to prepare the dataset."
        )

    if args.epochs < 1 or args.epochs > 10_000:
        raise ValueError(f"--epochs must be between 1 and 10000, got {args.epochs}")

    if args.batch < 1 or args.batch > 512:
        raise ValueError(f"--batch must be between 1 and 512, got {args.batch}")

    if args.imgsz < 32 or args.imgsz > 4096:
        raise ValueError(f"--imgsz must be between 32 and 4096, got {args.imgsz}")

    if args.patience < 1 or args.patience > args.epochs:
        raise ValueError(
            f"--patience must be between 1 and --epochs ({args.epochs}), got {args.patience}"
        )

    if not args.output_name.replace("-", "").replace("_", "").isalnum():
        raise ValueError(
            f"--output-name must be alphanumeric (dashes and underscores allowed), "
            f"got '{args.output_name}'"
        )


def train(args: argparse.Namespace) -> Path:
    """
    Run the YOLOv8 fine-tuning loop.

    Args:
        args: Parsed command-line arguments.

    Returns:
        Path to the saved best weights file.
    """
    from ultralytics import YOLO  # deferred import — only needed during training

    logger.info("Loading base weights: %s", args.weights)
    yolo = YOLO(args.weights)

    logger.info(
        "Starting training — epochs=%d, batch=%d, imgsz=%d, device='%s'",
        args.epochs,
        args.batch,
        args.imgsz,
        args.device or "auto",
    )

    results = yolo.train(
        data=str(args.data),
        epochs=args.epochs,
        batch=args.batch,
        imgsz=args.imgsz,
        device=args.device or None,
        patience=args.patience,
        seed=args.seed,
        project=str(REPO_ROOT / "runs" / "train"),
        name=args.output_name,
        exist_ok=True,
        verbose=True,
        plots=True,
    )

    # Copy best weights to models/
    best_weights: Path = Path(results.save_dir) / "weights" / "best.pt"
    if not best_weights.exists():
        raise FileNotFoundError(
            f"Training completed but best.pt not found at {best_weights}. "
            "Check the runs/ directory for details."
        )

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    dest = MODELS_DIR / f"{args.output_name}.pt"
    import shutil

    shutil.copy2(best_weights, dest)
    logger.info("Best weights copied to %s", dest)

    return dest


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Parse arguments, validate, and run training."""
    args = parse_args()

    try:
        validate_args(args)
    except (FileNotFoundError, ValueError) as exc:
        logger.error("%s", exc)
        sys.exit(1)

    try:
        saved_path = train(args)
        logger.info("Training complete. Model saved to: %s", saved_path)
        logger.info("Restart the API (python start.py) to load the new weights.")
    except Exception as exc:
        logger.exception("Training failed: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
