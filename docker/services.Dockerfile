FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng libglib2.0-0 libgl1 && rm -rf /var/lib/apt/lists/*
# install the union of pinned-per-service requirements (conflict-isolated files kept in repo)
COPY services/requirements/quality.txt /app/req/quality.txt
COPY services/requirements/expiry.txt /app/req/expiry.txt
COPY services/requirements/temperature.txt /app/req/temperature.txt
COPY services/requirements/inventory.txt /app/req/inventory.txt
COPY services/requirements/common.txt /app/req/common.txt
RUN cd /app/req && pip install --no-cache-dir -r common.txt -r quality.txt -r expiry.txt -r temperature.txt -r inventory.txt
# Keep source subsystem repos untouched so reusable code imports directly
COPY services /app/services
COPY computer-vision-quality-control /app/computer-vision-quality-control
COPY expiration-date-detection /app/expiration-date-detection
COPY OCR_Expiration_Date/OCR_Ensemble /app/OCR_Expiration_Date/OCR_Ensemble
COPY OCR_Expiration_Date/Image_Processing /app/OCR_Expiration_Date/Image_Processing
COPY inventory_optimization_replenishment /app/inventory_optimization_replenishment
ENV PYTHONUNBUFFERED=1
ENV SHARED_DIR=/app/core/var
WORKDIR /app/services
CMD ["sh", "-c", "uvicorn quality_api:app --host 0.0.0.0 --port 8101 & uvicorn expiry_api:app --host 0.0.0.0 --port 8102 & uvicorn temperature_api:app --host 0.0.0.0 --port 8103 & uvicorn inventory_api:app --host 0.0.0.0 --port 8104 & wait"]
