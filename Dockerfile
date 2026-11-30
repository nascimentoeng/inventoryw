FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY llm_client.py db.py app_v2_ui_en_v6.py catalog_gaw_whitby.json vesuvius_logo.jpg ./

ENV DATA_DIR=/data \
    HOST=0.0.0.0 \
    PORT=8080

VOLUME /data
EXPOSE 8080

CMD ["python", "app_v2_ui_en_v6.py"]
