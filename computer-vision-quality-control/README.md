# Computer Vision Quality Control

[![MIT License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/downloads/)
[![CI](https://github.com/SaiVenkataGaneshBandaluppi/computer-vision-quality-control/actions/workflows/ci.yml/badge.svg)](https://github.com/SaiVenkataGaneshBandaluppi/computer-vision-quality-control/actions/workflows/ci.yml)

Real-time manufacturing defect detection using YOLOv8 and OpenCV, served through a production-ready FastAPI backend.

[Demo GIF here]

---

## What It Does

Analyses images of manufactured products and detects surface defects — scratches, cracks, holes, contamination, and more — in under 50 ms per image. Designed for integration into automated quality control pipelines where a camera inspects products on a conveyor line or at a test station.

Upload an image via the REST API and receive structured JSON with defect type, confidence score, and bounding box coordinates. Supports all 15 categories from the MVTec Anomaly Detection benchmark dataset.

---

## Features

- **Real-time inference** — YOLOv8n delivers sub-50 ms detection on CPU
- **15 MVTec AD categories** — bottle, cable, capsule, carpet, grid, hazelnut, leather, metal_nut, pill, screw, tile, toothbrush, transistor, wood, zipper
- **OpenCV preprocessing pipeline** — CLAHE contrast enhancement, fast non-local means denoising, letterbox resize
- **Production-ready API** — rate limiting, security headers, structured error responses
- **Graceful degradation** — API stays up and reports degraded status if model weights are missing
- **Docker support** — single-command containerised deployment
- **CI pipeline** — automated pip-audit, bandit, and pytest on every push

---

## Architecture

```
┌─────────────────────────────────────────────────────┐
│                   FastAPI Application                │
│                                                      │
│  POST /predict ──► Preprocessor ──► YOLOv8 Model    │
│                        │                  │          │
│               Validate bytes       Detect defects   │
│               Decode image         Return boxes      │
│               Denoise (CLAHE)                        │
│               Resize (letterbox)                     │
│                                                      │
│  GET /health   ──► Model status + uptime             │
│  GET /categories ► Supported MVTec categories        │
└─────────────────────────────────────────────────────┘
         │
         ▼
  YOLOv8n weights
  (models/yolov8n-mvtec-v1.pt)
  Fine-tuned on MVTec AD dataset
```

---

## Supported Defect Categories

All 15 MVTec Anomaly Detection benchmark categories:

| Category | Defect Types |
|---|---|
| bottle | broken_large, broken_small, contamination |
| cable | bent_wire, cable_swap, combined, cut_inner_insulation, cut_outer_insulation, missing_cable, poke_insulation |
| capsule | crack, faulty_imprint, poke, scratch, squeeze |
| carpet | color, cut, hole, metal_contamination, thread |
| grid | bent, broken, glue, metal_contamination, thread |
| hazelnut | crack, cut, hole, print |
| leather | color, cut, fold, glue, poke |
| metal_nut | bent, color, flip, scratch |
| pill | color, combined, contamination, crack, faulty_imprint, pill_type, scratch |
| screw | manipulated_front, scratch_head, scratch_neck, thread_side, thread_top |
| tile | crack, glue_strip, gray_stroke, oil, rough |
| toothbrush | defective |
| transistor | bent_lead, cut_lead, damaged_case, misplaced |
| wood | color, combined, hole, liquid, scratch |
| zipper | broken_teeth, fabric_border, fabric_interior, rough, split_teeth, squeezed_teeth |

---

## Tech Stack

- **YOLOv8** (Ultralytics 8.3.x) — object detection model
- **FastAPI 0.115** — async REST API framework
- **OpenCV 4.11** (headless) — image preprocessing
- **PyTorch 2.6** — model inference backend
- **Pydantic v2** — request/response validation
- **slowapi** — rate limiting
- **Pytest** — test suite

---

## Prerequisites

- Python 3.11
- 4 GB RAM minimum (8 GB recommended for training)
- CUDA GPU optional (CPU inference supported)

---

## Setup

### 1. Clone the repository

```bash
git clone https://github.com/SaiVenkataGaneshBandaluppi/computer-vision-quality-control.git
cd computer-vision-quality-control
```

### 2. Create a virtual environment

```bash
python -m venv venv
source venv/bin/activate        # Linux/macOS
venv\Scripts\activate           # Windows
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment (optional)

```bash
cp .env.example .env
# Edit .env to override defaults if needed
```

### 5. Run the API

```bash
python start.py
```

The API will be available at `http://localhost:8007`.

---

## Download the Dataset

```bash
# Download all 15 MVTec AD categories (approx 4.9 GB)
python scripts/download_dataset.py

# Download specific categories only
python scripts/download_dataset.py --categories bottle metal_nut screw

# Custom output directory
python scripts/download_dataset.py --data-dir /path/to/data
```

---

## Train the Model

```bash
# Full training run (100 epochs, GPU auto-detected)
python scripts/train.py

# Quick smoke test
python scripts/train.py --epochs 5 --batch 4

# CPU-only training
python scripts/train.py --device cpu --epochs 50 --batch 8

# Custom output name
python scripts/train.py --output-name my-model-v2
```

Best weights are saved automatically to `models/` after training completes. Restart the API to load the new weights.

---

## Docker

```bash
# Build
docker build -t cv-quality-control .

# Run
docker run -p 8007:8007 -v $(pwd)/models:/app/models cv-quality-control
```

---

## API Endpoints

### `POST /predict`

Analyse an image for manufacturing defects.

**Request:** `multipart/form-data`

| Field | Type | Required | Description |
|---|---|---|---|
| `file` | image file | Yes | JPEG, PNG, BMP, or WebP — max 10 MB |
| `category` | string | No | MVTec AD category hint (e.g. `metal_nut`) |

**Response:**

```json
{
  "defect_detected": true,
  "defect_type": "scratch",
  "confidence": 0.87,
  "bounding_boxes": [[10.0, 20.0, 100.0, 80.0]],
  "detections": [
    {
      "defect_type": "scratch",
      "confidence": 0.87,
      "bounding_box": {"x1": 10.0, "y1": 20.0, "x2": 100.0, "y2": 80.0}
    }
  ],
  "category": "metal_nut",
  "processing_time_ms": 42.1,
  "model_version": "yolov8n-mvtec-v1"
}
```

---

### `GET /health`

Check API and model status.

```json
{
  "status": "healthy",
  "model_loaded": true,
  "model_version": "yolov8n-mvtec-v1",
  "uptime_seconds": 3600.0
}
```

---

### `GET /categories`

List supported product categories.

```json
{
  "categories": ["bottle", "cable", "capsule", "..."],
  "total": 15
}
```

---

## Example curl Commands

```bash
# Check health
curl http://localhost:8007/health

# List categories
curl http://localhost:8007/categories

# Predict — image only
curl -X POST http://localhost:8007/predict \
  -F "file=@/path/to/product_image.jpg"

# Predict — with category hint
curl -X POST http://localhost:8007/predict \
  -F "file=@/path/to/metal_nut.png" \
  -F "category=metal_nut"
```

---

## Project Structure

```
computer-vision-quality-control/
├── app/
│   ├── main.py                  # FastAPI app, middleware, lifespan
│   ├── routers/
│   │   ├── inference.py         # POST /predict
│   │   └── health.py            # GET /health, GET /categories
│   ├── core/
│   │   ├── model.py             # YOLOv8 loading and inference wrapper
│   │   ├── preprocessor.py      # OpenCV pipeline
│   │   └── config.py            # All settings via pydantic-settings
│   └── schemas/
│       └── prediction.py        # Pydantic request/response models
├── models/                      # Model weights (gitignored)
├── data/                        # Dataset files (gitignored)
├── tests/                       # Pytest test suite
├── scripts/
│   ├── download_dataset.py      # MVTec AD download and conversion
│   └── train.py                 # YOLOv8 fine-tuning
├── .github/workflows/ci.yml     # GitHub Actions CI
├── Dockerfile
├── requirements.txt
└── start.py
```

---

## License

MIT License — see [LICENSE](LICENSE) for details.
