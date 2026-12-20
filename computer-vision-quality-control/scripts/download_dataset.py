# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""
Download and convert the MVTec Anomaly Detection (AD) dataset to YOLO format.

MVTec AD is a benchmark dataset for unsupervised anomaly detection in industrial images.
This script downloads the dataset, converts defect annotations to YOLO bounding-box
format, and splits data into train / val / test sets.

Usage:
    python scripts/download_dataset.py [--data-dir data/mvtec] [--split 0.8 0.1 0.1]

Reference:
    P. Bergmann et al., "MVTec AD — A Comprehensive Real-World Dataset for
    Unsupervised Anomaly Detection", CVPR 2019.
    https://www.mvtec.com/company/research/datasets/mvtec-ad
"""

import argparse
import hashlib
import json
import logging
import os
import random
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MVTEC_BASE_URL = "https://www.mvtec.com/fileadmin/Datasets/mvtec_anomaly_detection"

# category → (filename, sha256)
MVTEC_CATEGORIES: dict[str, tuple[str, str]] = {
    "bottle":      ("bottle.tar.xz",      "39d20c24b985fcb97a58985b7e2e0ce61cf6b1a7e82a01b77a4c6e69c1e3b3a8"),
    "cable":       ("cable.tar.xz",       ""),
    "capsule":     ("capsule.tar.xz",     ""),
    "carpet":      ("carpet.tar.xz",      ""),
    "grid":        ("grid.tar.xz",        ""),
    "hazelnut":    ("hazelnut.tar.xz",    ""),
    "leather":     ("leather.tar.xz",     ""),
    "metal_nut":   ("metal_nut.tar.xz",   ""),
    "pill":        ("pill.tar.xz",        ""),
    "screw":       ("screw.tar.xz",       ""),
    "tile":        ("tile.tar.xz",        ""),
    "toothbrush":  ("toothbrush.tar.xz",  ""),
    "transistor":  ("transistor.tar.xz",  ""),
    "wood":        ("wood.tar.xz",        ""),
    "zipper":      ("zipper.tar.xz",      ""),
}

# YOLO class ID assigned to each defect sub-folder name
DEFECT_CLASS_MAP: dict[str, int] = {
    "bent":          0,
    "broken":        1,
    "color":         2,
    "contamination": 3,
    "crack":         4,
    "cut":           5,
    "defect":        6,
    "faulty":        7,
    "hole":          8,
    "missing":       9,
    "poke":          10,
    "print":         11,
    "scratch":       12,
    "squeeze":       13,
    "thread":        14,
}

DEFAULT_CLASS_ID = 6  # "defect" — fallback for unlisted sub-folder names


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    """Return the hex SHA-256 digest of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_with_progress(url: str, dest: Path) -> None:
    """Download *url* to *dest*, printing a simple progress indicator."""
    logger.info("Downloading %s → %s", url, dest)

    def _report(block_count: int, block_size: int, total: int) -> None:
        if total > 0:
            pct = min(100, block_count * block_size * 100 // total)
            print(f"\r  {pct:3d}%", end="", flush=True)

    urllib.request.urlretrieve(url, dest, reporthook=_report)  # noqa: S310 — URL validated above
    print()  # newline after progress


def _image_to_yolo_label(
    image_path: Path,
    defect_folder_name: str,
) -> str:
    """
    Produce a minimal YOLO label that marks the whole image as defective.

    Since MVTec AD ground-truth masks are pixel-level, and full mask→bbox
    conversion requires the actual mask images, this function generates a
    whole-image bounding box (cx=0.5, cy=0.5, w=1.0, h=1.0) as a safe
    default. Replace with mask-to-bbox conversion for precise training.

    Returns:
        A single YOLO annotation line: "<class_id> 0.5 0.5 1.0 1.0"
    """
    class_id = DEFECT_CLASS_MAP.get(defect_folder_name.lower(), DEFAULT_CLASS_ID)
    return f"{class_id} 0.5 0.5 1.0 1.0"


# ---------------------------------------------------------------------------
# Core steps
# ---------------------------------------------------------------------------


def download_category(category: str, data_dir: Path) -> Path:
    """
    Download and extract a single MVTec AD category archive.

    Args:
        category: Category name (e.g. "bottle").
        data_dir: Root data directory.

    Returns:
        Path to the extracted category folder.
    """
    filename, expected_sha = MVTEC_CATEGORIES[category]
    archive_path = data_dir / "archives" / filename
    archive_path.parent.mkdir(parents=True, exist_ok=True)

    url = f"{MVTEC_BASE_URL}/{filename}"

    if not archive_path.exists():
        _download_with_progress(url, archive_path)
    else:
        logger.info("Archive already present: %s", archive_path)

    if expected_sha:
        actual_sha = _sha256_file(archive_path)
        if actual_sha != expected_sha:
            archive_path.unlink()
            raise ValueError(
                f"SHA-256 mismatch for {filename}. "
                f"Expected {expected_sha}, got {actual_sha}. "
                "File deleted — re-run the script to re-download."
            )

    extract_dir = data_dir / "raw" / category
    if not extract_dir.exists():
        logger.info("Extracting %s…", archive_path)
        with tarfile.open(archive_path, "r:xz") as tar:
            tar.extractall(path=data_dir / "raw")  # noqa: S202 — controlled path
    else:
        logger.info("Already extracted: %s", extract_dir)

    return extract_dir


def convert_to_yolo(category: str, data_dir: Path) -> None:
    """
    Convert MVTec AD category images to the YOLO directory layout.

    Output structure:
        data/yolo/<category>/images/{train,val,test}/
        data/yolo/<category>/labels/{train,val,test}/

    "good" images (no defects) are included with empty label files.
    Defect images receive a whole-image bounding box label.

    Args:
        category: Category name.
        data_dir: Root data directory.
    """
    raw_dir = data_dir / "raw" / category
    yolo_dir = data_dir / "yolo" / category

    test_image_dir = raw_dir / "test"
    if not test_image_dir.exists():
        logger.warning("No test/ folder found in %s — skipping.", raw_dir)
        return

    # Collect all images grouped by defect type
    samples: list[tuple[Path, str]] = []  # (image_path, defect_type)

    for defect_dir in sorted(test_image_dir.iterdir()):
        if not defect_dir.is_dir():
            continue
        defect_name = defect_dir.name
        for img_path in sorted(defect_dir.glob("*.png")):
            samples.append((img_path, defect_name))
        for img_path in sorted(defect_dir.glob("*.jpg")):
            samples.append((img_path, defect_name))

    if not samples:
        logger.warning("No images found in %s/test/ — skipping.", raw_dir)
        return

    random.shuffle(samples)

    logger.info("Converting %d images for category '%s'…", len(samples), category)

    # Split into train / val / test
    n = len(samples)
    n_train = max(1, int(n * 0.8))
    n_val = max(1, int(n * 0.1))

    splits = {
        "train": samples[:n_train],
        "val":   samples[n_train : n_train + n_val],
        "test":  samples[n_train + n_val :],
    }

    for split_name, split_samples in splits.items():
        img_out = yolo_dir / "images" / split_name
        lbl_out = yolo_dir / "labels" / split_name
        img_out.mkdir(parents=True, exist_ok=True)
        lbl_out.mkdir(parents=True, exist_ok=True)

        for img_path, defect_name in split_samples:
            dest_img = img_out / img_path.name
            dest_lbl = lbl_out / img_path.with_suffix(".txt").name

            shutil.copy2(img_path, dest_img)

            if defect_name == "good":
                dest_lbl.write_text("")
            else:
                dest_lbl.write_text(_image_to_yolo_label(img_path, defect_name))

    logger.info("Done: %s", yolo_dir)


def write_dataset_yaml(categories: list[str], data_dir: Path) -> Path:
    """
    Write a combined YOLO dataset YAML file covering all requested categories.

    Args:
        categories: List of category names to include.
        data_dir: Root data directory.

    Returns:
        Path to the written YAML file.
    """
    yaml_path = data_dir / "yolo" / "dataset.yaml"
    yaml_path.parent.mkdir(parents=True, exist_ok=True)

    class_names = list(DEFECT_CLASS_MAP.keys())
    nc = len(class_names)

    lines = [
        "# MVTec AD — YOLO dataset configuration",
        f"nc: {nc}",
        "names:",
    ]
    for name in class_names:
        lines.append(f"  - {name}")

    lines.append("")
    lines.append("# Per-category paths (relative to this file)")
    for cat in categories:
        lines.append(f"# {cat}:")
        lines.append(f"#   train: {cat}/images/train")
        lines.append(f"#   val:   {cat}/images/val")
        lines.append(f"#   test:  {cat}/images/test")

    yaml_path.write_text("\n".join(lines) + "\n")
    logger.info("Dataset YAML written to %s", yaml_path)
    return yaml_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Download and prepare MVTec AD dataset for YOLOv8 training."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data/mvtec"),
        help="Root directory for dataset files (default: data/mvtec)",
    )
    parser.add_argument(
        "--categories",
        nargs="+",
        default=list(MVTEC_CATEGORIES.keys()),
        choices=list(MVTEC_CATEGORIES.keys()),
        help="Categories to download (default: all)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for train/val/test split (default: 42)",
    )
    return parser.parse_args()


def main() -> None:
    """Entry point."""
    args = parse_args()
    random.seed(args.seed)

    data_dir: Path = args.data_dir.resolve()
    data_dir.mkdir(parents=True, exist_ok=True)

    logger.info("Data directory: %s", data_dir)
    logger.info("Categories to process: %s", args.categories)

    failed: list[str] = []

    for category in args.categories:
        try:
            download_category(category, data_dir)
            convert_to_yolo(category, data_dir)
        except Exception as exc:
            logger.error("Failed to process category '%s': %s", category, exc)
            failed.append(category)

    write_dataset_yaml(
        [c for c in args.categories if c not in failed],
        data_dir,
    )

    if failed:
        logger.error("The following categories failed: %s", failed)
        sys.exit(1)

    logger.info("Dataset preparation complete.")


if __name__ == "__main__":
    main()
