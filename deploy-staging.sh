#!/usr/bin/env bash
# deploy-staging.sh — build + run Kronos locally on this workstation's own
# Docker Desktop engine, as a staging/integration environment separate from
# the production deployment on DockerusMaximus (see deploy.sh).
#
# No SSH, no remote sync — everything happens against the local Docker
# engine, in the current working tree. Isolated from prod by container name
# (kronos-staging) and volume (kronos-staging-data); see
# docker-compose.staging.yml.
#
# Usage (from project root, in Git Bash):
#   bash deploy-staging.sh

set -euo pipefail

CONTAINER="kronos-staging"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.staging.yml)

# ── guards ────────────────────────────────────────────────────────────────────
if [[ ! -f "Dockerfile" ]]; then
  echo "✗  Run this script from the project root (where Dockerfile lives)." >&2
  exit 1
fi

# ── 1. local tests (fast pre-check — the real gate is the Dockerfile) ─────────
# The image build runs the same suite and refuses to produce an image on any
# failure, so staging cannot run red code either; stopping here just fails fast.
echo "▸ Running tests…"
if ! command -v python &>/dev/null; then
  echo "⚠  python is not on PATH — local tests SKIPPED. The image build will still run them."
else
  rc=0
  python -m pytest tests/ -q --tb=short || rc=$?
  case $rc in
    0) echo "✓ Tests passed" ;;
    5) echo "✗  pytest collected NO tests — that is not a pass. Aborting." >&2; exit 1 ;;
    *) echo "✗  Tests FAILED (pytest exit $rc) — aborting." >&2; exit 1 ;;
  esac

  # E2E is NOT covered by the Dockerfile gate (no browser in the image), so this
  # local run is its only gate.
  echo "▸ Running E2E (Playwright)…"
  rc=0
  python -m pytest tests/e2e -q --tb=short -p no:cacheprovider || rc=$?
  case $rc in
    0) echo "✓ E2E passed" ;;
    5) echo "✗  E2E collected NO tests — that is not a pass. Aborting." >&2; exit 1 ;;
    *) echo "✗  E2E FAILED (pytest exit $rc) — aborting." >&2; exit 1 ;;
  esac
fi

# ── 2. build + (re)create the staging container ────────────────────────────────
echo "▸ Building image and recreating the staging container…"
"${COMPOSE[@]}" up -d --build --force-recreate
docker image prune -f > /dev/null
echo "✓ Container recreated"

# ── 3. verify the new container is healthy ────────────────────────────────────
echo "▸ Waiting for health check…"
for i in $(seq 1 12); do
  STATUS=$(docker inspect --format='{{.State.Health.Status}}' "$CONTAINER" 2>/dev/null || echo 'starting')
  if [[ "$STATUS" == "healthy" ]]; then
    echo "✓ Container is healthy"
    break
  fi
  if [[ "$i" -eq 12 ]]; then
    echo "✗  Container did not reach healthy state after 60 s — check: docker logs $CONTAINER" >&2
    exit 1
  fi
  sleep 5
done

# ── 4. smoke test ─────────────────────────────────────────────────────────────
# Same GET-only checks deploy.sh runs against prod (see bin/smoke.py).
URL="http://localhost:${APP_PORT:-8765}"
echo "▸ Smoke-testing $URL…"
if ! command -v python &>/dev/null; then
  echo "✗  python is not on PATH — smoke test SKIPPED. Staging is UNVERIFIED." >&2
  exit 1
fi
# With the staging sign-in on, put one of its CLI tokens in KRONOS_SMOKE_TOKEN.
if ! python bin/smoke.py "$URL"; then
  echo "✗  Smoke test FAILED — check: docker logs $CONTAINER" >&2
  exit 1
fi
if ! KRONOS_LOCAL_URL="$URL" KRONOS_LOCAL_TOKEN="${KRONOS_SMOKE_TOKEN:-}" python bin/kronos.py check; then
  echo "✗  kronos check FAILED — the CLI's reads do not work against $URL" >&2
  exit 1
fi

# ── done ──────────────────────────────────────────────────────────────────────
echo ""
echo "🚀  $URL  (staging — separate volume from prod, local to this workstation)"
