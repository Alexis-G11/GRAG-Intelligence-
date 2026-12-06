
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        libmagic1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY wheelhouse /wheelhouse

RUN python -m pip install \
    --no-index \
    --find-links=/wheelhouse \
    setuptools wheel \
    && python -m pip install \
    --no-index \
    --find-links=/wheelhouse \
    grag-intelligence-api

COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
