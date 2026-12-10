FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Copy shared database package and Caller Service
COPY packages/electoral_db /app/packages/electoral_db
COPY caller-service /app/caller-service

WORKDIR /app/caller-service

# requirements.txt installs sibling ../packages/electoral_db and FastAPI/Uvicorn
RUN pip install --upgrade pip \
    && pip install -r requirements.txt

ENV HOST=0.0.0.0 \
    PORT=8001

EXPOSE 8001

# No automatic database migrations at startup; schema is managed separately via Alembic.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8001}"]
