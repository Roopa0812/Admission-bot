# syntax=docker/dockerfile:1
# Admission Bot: one image for the API, the dashboard and the worker.
# Build:  docker compose build        Run:  docker compose up -d

# ---------------------------------------------------------------- stage 1: staff dashboard
# Node.js is used only here, to build the React dashboard. It is not in the final image, and you
# do not need Node installed on your own machine.
FROM node:22-alpine AS dashboard
WORKDIR /build
COPY frontend/dashboard/package.json frontend/dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/dashboard/ ./
RUN npm run build

# ---------------------------------------------------------------- stage 2: the app
FROM python:3.13-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# Dependencies first: this layer is cached until requirements.txt changes.
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Never run as root inside the container.
RUN useradd --create-home --uid 10001 app

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY scripts ./scripts
COPY eval ./eval
COPY data/institutions ./data/institutions
COPY frontend/chat ./frontend/chat
COPY frontend/widget ./frontend/widget
COPY --from=dashboard /build/dist ./frontend/dashboard/dist

# Uploaded documents live here; docker-compose.yml mounts a named volume on it.
RUN mkdir -p /app/data/uploads && chown -R app:app /app/data
USER app

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
    CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# Apply database migrations, then start the server. Written inline (no shell script file) so
# Windows line endings (CRLF) can never break it.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
