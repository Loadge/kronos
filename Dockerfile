# syntax=docker/dockerfile:1.7

# ---------- base: runtime deps only -----------------------------------------
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/backend

# tzdata is needed so zoneinfo ("Europe/Madrid") resolves inside the container.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt

# ---------- test: runs the suite (minus e2e) at build time ------------------
FROM base AS test
COPY requirements-dev.txt ./
RUN pip install -r requirements-dev.txt
COPY . .
# Any non-zero pytest exit fails the build — including 5 ("collected nothing").
RUN pytest -q && touch /tmp/tests-passed

# ---------- runtime: slim final image ---------------------------------------
FROM base AS runtime

# The gate. BuildKit skips stages the target doesn't reference, so without this
# COPY the test stage above never runs when building --target runtime.
COPY --from=test /tmp/tests-passed /tmp/tests-passed

# Non-root user for defense-in-depth.
RUN useradd --create-home --uid 1000 --shell /bin/bash kronos

COPY --chown=kronos:kronos backend /app/backend
COPY --chown=kronos:kronos alembic /app/alembic
COPY --chown=kronos:kronos alembic.ini /app/alembic.ini
COPY --chown=kronos:kronos entrypoint.sh /app/entrypoint.sh

# /app/keys holds the key that encrypts the authenticator secret; compose mounts a volume of its
# own there, apart from /app/data, so a copy of the database never carries its key.
RUN chmod +x /app/entrypoint.sh \
    && mkdir -p /app/data /app/keys \
    && chown -R kronos:kronos /app/data /app/keys \
    && chmod 700 /app/keys

ENV KRONOS_DATA_DIR=/app/data \
    KRONOS_SECRET_KEY_FILE=/app/keys/kronos.key \
    TZ=Europe/Madrid \
    APP_PORT=8765

USER kronos

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys,os; \
port=os.environ.get('APP_PORT','8765'); \
sys.exit(0 if urllib.request.urlopen(f'http://localhost:{port}/healthz',timeout=3).status==200 else 1)" || exit 1

ENTRYPOINT ["/app/entrypoint.sh"]
