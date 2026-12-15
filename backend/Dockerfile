FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Copy shared database package, state GeoJSON, and Analytics Backend
COPY packages/electoral_db /app/packages/electoral_db
COPY INDIA/INDIA_STATES.geojson /app/INDIA/INDIA_STATES.geojson
COPY backend /app/backend

# Install shared electoral_db package and Analytics Backend dependencies
RUN pip install --upgrade pip \
    && pip install /app/packages/electoral_db \
    && pip install \
        "fastapi>=0.115.0" \
        "httpx>=0.28.1" \
        "python-dotenv>=1.0.1" \
        "strawberry-graphql[fastapi]>=0.280.0" \
        "uvicorn[standard]>=0.30.0" \
        "google-genai>=1.0.0" \
        "openai>=1.50.0" \
        "python-multipart>=0.0.9" \
        "bullmq>=3.7.0" \
        "redis>=5.0.0" \
        "indic-transliteration>=2.3.117" \
        "krutidev-unicode>=1.0.1"

WORKDIR /app/backend

ENV HOST=0.0.0.0 \
    PORT=8000 \
    GIS_EMBEDDED_WORKER=false \
    GIS_STATES_FILE=/app/INDIA/INDIA_STATES.geojson

EXPOSE 8000

# No automatic database migrations at startup; schema is managed separately via Alembic.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
