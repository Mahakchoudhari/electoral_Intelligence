FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Copy shared database ORM package, shared GIS integrity engines, and dedicated worker
COPY packages/electoral_db /app/packages/electoral_db
COPY backend/app /app/backend/app
COPY workers/gis_worker /app/workers/gis_worker

RUN pip install --upgrade pip \
    && pip install /app/packages/electoral_db \
    && pip install /app/workers/gis_worker \
    && pip install \
        "fastapi>=0.115.0" \
        "httpx>=0.28.1" \
        "pydantic>=2.0.0" \
        "python-multipart>=0.0.9" \
        "indic-transliteration>=2.3.117" \
        "krutidev-unicode>=1.0.1" \
        "bullmq>=3.7.0" \
        "redis>=5.0.0"

WORKDIR /app/workers/gis_worker

ENV PYTHONPATH="/app/backend:/app/workers/gis_worker" \
    GIS_QUEUE_BACKEND="postgres" \
    GIS_WORKER_SPATIAL_CONCURRENCY="2" \
    GIS_WORKER_DB_CONCURRENCY="4" \
    GIS_AI_MAX_CONCURRENCY="3" \
    GIS_WORKER_PROCESS_POOL_WORKERS="2" \
    GIS_WORKER_JOB_CONCURRENCY="2" \
    DB_POOL_MIN_SIZE="2" \
    DB_POOL_MAX_SIZE="6"

# Internal worker process with DB-backed heartbeats; no public HTTP endpoint exposed.
# No automatic database migrations at startup.
CMD ["python", "-m", "gis_worker.main"]
