# Estágio 1: Build do Frontend (React + TypeScript + Vite)
FROM node:22-alpine AS frontend-builder
WORKDIR /app/frontend

COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci || npm install

COPY frontend/ ./
RUN npm run build

# Estágio 2: Runtime Python (FastAPI + WebRTC + PipeWire client)
FROM python:3.13-slim AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend/src \
    CELULAR_MIC_LOG_DIR=/app/data/logs \
    CELULAR_MIC_CERT_DIR=/app/data/certs

RUN apt-get update && apt-get install -y --no-install-recommends \
    pulseaudio-utils \
    pipewire-bin \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend/src /app/backend/src
COPY --from=frontend-builder /app/frontend/dist /app/frontend/dist

RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/data/logs /app/data/certs \
    && chown -R appuser:appuser /app/data

USER appuser

EXPOSE 8443

CMD ["python", "-u", "-m", "celular_mic.main"]
