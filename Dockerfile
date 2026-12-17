# Stage 1: Build React + Vite + Three.js studio frontend
FROM node:22-slim AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python 3.12 runtime serving FastAPI API + WebSockets + built SPA
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NATASHAI_DEFAULT_MODEL=gemini-4-carbon \
    NATASHAI_OFFLINE=0

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libgl1 \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend/app ./backend/app
COPY backend/pyproject.toml ./backend/pyproject.toml
COPY skills ./skills
COPY scripts ./scripts
COPY evals/fixtures ./evals/fixtures
COPY --from=frontend-builder /build/frontend/dist ./frontend/dist

RUN mkdir -p /app/backend/data/uploads

WORKDIR /app/backend
EXPOSE 8785

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8785"]
