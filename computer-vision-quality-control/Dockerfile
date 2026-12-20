# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
# Build:  docker build -t cv-quality-control .
# Run:    docker run -p 8007:8007 cv-quality-control

FROM python:3.11-slim

# Prevent .pyc files and enable unbuffered stdout/stderr for logging
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Install OS-level dependencies required by OpenCV headless and ultralytics
RUN apt-get update && apt-get install -y --no-install-recommends \
        libglib2.0-0 \
        libsm6 \
        libxext6 \
        libxrender-dev \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies before copying application code
# so Docker layer cache is reused on code-only changes
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Copy only the application source — no data, models, scripts, or notebooks
COPY app/ ./app/
COPY start.py .

# Create the models directory so the app can write weights at runtime
RUN mkdir -p models

# Non-root user for security
RUN adduser --disabled-password --gecos "" appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8007

CMD ["python", "start.py"]
