# Build Stage 1: Build React frontend
FROM node:25-alpine@sha256:bdf2cca6fe3dabd014ea60163eca3f0f7015fbd5c7ee1b0e9ccb4ced6eb02ef4 AS frontend-builder
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Build Stage 2: Python Serving Backend
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    git \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user (UID 1000 for Hugging Face Spaces compatibility)
RUN useradd -m -u 1000 appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir huggingface_hub sqlalchemy "psycopg[binary]" pymysql

# Copy application code
COPY pyproject.toml .
COPY src/ src/
COPY configs/ configs/
COPY config/ config/
COPY db/ db/
COPY NOTICE .
COPY README.md .

RUN pip install --no-cache-dir --no-deps -e .

# Copy compiled frontend into directory served by FastAPI
COPY --from=frontend-builder /build/dist frontend/dist

# Ensure writable directories for persistent audit logs and uploads under non-root user
RUN mkdir -p /app/reports /app/db/uploads && chown -R appuser:appuser /app
USER appuser

EXPOSE 7860 8000

ENV APP_PROFILE=demo
ENV PORT=7860
ENV HOST=0.0.0.0
ENV MODEL_BACKEND=mock

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -f http://localhost:${PORT:-7860}/ready || exit 1

CMD ["sh", "-c", "uvicorn t2s.serving.app:app --host 0.0.0.0 --port ${PORT:-7860}"]
