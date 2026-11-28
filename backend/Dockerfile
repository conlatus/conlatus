# syntax=docker/dockerfile:1.7
# ---------------------------------------------------------------------------
# Conlatus API — multi-stage build
#
#   docker build -f backend/Dockerfile -t conlatus-api .
#   docker run --env-file .env -p 8000:8000 conlatus-api
#
# Runs as an unprivileged user, with a pinned Python base image, byte-compiled
# dependencies and a healthcheck wired to /livez.
# ---------------------------------------------------------------------------
FROM python:3.11-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

# Build toolchain is needed for wheels that lack prebuilt binaries.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./requirements.txt

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt \
    && find /opt/venv -type d -name '__pycache__' -prune -exec rm -rf {} +


FROM python:3.11-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    ENVIRONMENT=production \
    PORT=8000

# Runtime shared libraries only (no compilers in the final image).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin conlatus

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY backend/ ./backend/

RUN chown -R conlatus:conlatus /app
USER conlatus

WORKDIR /app/backend

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/livez" || exit 1

# --workers stays at 1: interview session state is in-process. Scale out by
# running more replicas behind a load balancer with sticky candidate sessions,
# or by introducing a shared session store first.
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT} --workers ${WEB_CONCURRENCY:-1} --proxy-headers --forwarded-allow-ips='*' --no-server-header"]
