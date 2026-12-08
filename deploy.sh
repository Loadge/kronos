#!/usr/bin/env bash
# deploy.sh — sync + rebuild Kronos on the Docker host
#
# Usage (from project root, in Git Bash or WSL):
#   bash deploy.sh
#
# Where it deploys is NOT in this file (the repo is public). Set these in a
# git-ignored `deploy.env` next to this script (see deploy.env.example), or in
# the environment (CI variables):
#   DEPLOY_HOST        ssh host or ~/.ssh/config alias of the Docker host
#   DEPLOY_PATH        directory on that host holding the compose project
#   DEPLOY_URL         URL the smoke test hits once the container is up
#   DEPLOY_CONTAINER   container name (optional, default: kronos)
#   DEPLOY_SKIP_TESTS  set to 1 ONLY from CI, after its test stage passed (optional)
#   DEPLOY_TOKEN       a read-only CLI token of the deployed Kronos, when its sign-in is on (optional):
#                      the smoke test and `kronos check` send it, and the smoke test also
#                      checks that a request without it is refused (the lock is on)

set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "$DEPLOY_DIR/deploy.env" ]]; then
  # The environment wins over the file: keep what is already set, load the file for the
  # rest, then put the explicit values back. (Without this a stale deploy.env silently
  # overrode DEPLOY_HOST=... and aimed the script at the real host.)
  _saved="$(declare -p DEPLOY_HOST DEPLOY_PATH DEPLOY_URL DEPLOY_CONTAINER DEPLOY_SKIP_TESTS DEPLOY_TOKEN 2>/dev/null || true)"
  # shellcheck disable=SC1091
  source "$DEPLOY_DIR/deploy.env"
  eval "$_saved"
fi
: "${DEPLOY_HOST:?DEPLOY_HOST is not set - put it in deploy.env or the environment}"
: "${DEPLOY_PATH:?DEPLOY_PATH is not set - put it in deploy.env or the environment}"
: "${DEPLOY_URL:?DEPLOY_URL is not set - put it in deploy.env or the environment}"
HOST="$DEPLOY_HOST"
REMOTE="$DEPLOY_PATH"
URL="$DEPLOY_URL"
CONTAINER="${DEPLOY_CONTAINER:-kronos}"

# ── guards ────────────────────────────────────────────────────────────────────
if [[ ! -f "Dockerfile" ]]; then
  echo "✗  Run this script from the project root (where Dockerfile lives)." >&2
  exit 1
fi

# ── 1. local tests (fast pre-check — the real gate is the Dockerfile) ─────────
# The image build runs the same suite and refuses to produce an image on any
# failure, so a red run here can never deploy. Stopping now just fails in
# seconds instead of after syncing a broken tree to $REMOTE.
echo "▸ Running tests…"
if [[ "${DEPLOY_SKIP_TESTS:-0}" == "1" ]]; then
  # For CI: the pipeline's test stage already ran unit + E2E on this exact commit and
  # this job only runs after it. The image build below still runs the unit suite.
  echo "⚠  DEPLOY_SKIP_TESTS=1 — local tests and E2E SKIPPED here; the caller must have run them."
elif ! command -v python &>/dev/null; then
  echo "⚠  python is not on PATH — local tests SKIPPED. The image build will still run them."
else
  rc=0
  python -m pytest tests/ -q --tb=short || rc=$?
  case $rc in
    0) echo "✓ Tests passed" ;;
    # Exit 5 is "collected nothing". It is the dangerous one: no failures to
    # read, and indistinguishable from a pass unless you say so out loud.
    5) echo "✗  pytest collected NO tests — that is not a pass. Aborting." >&2; exit 1 ;;
    *) echo "✗  Tests FAILED (pytest exit $rc) — aborting, nothing synced." >&2; exit 1 ;;
  esac

  # E2E is NOT covered by the Dockerfile gate (no browser in the image), so this
  # local run is its only gate: red here must stop the deploy, not warn.
  echo "▸ Running E2E (Playwright)…"
  rc=0
  python -m pytest tests/e2e -q -n 8 --tb=short -p no:cacheprovider || rc=$?
  case $rc in
    0) echo "✓ E2E passed" ;;
    5) echo "✗  E2E collected NO tests — that is not a pass. Aborting." >&2; exit 1 ;;
    *) echo "✗  E2E FAILED (pytest exit $rc) — aborting, nothing synced." >&2; exit 1 ;;
  esac
fi

# ── 2. sync files ─────────────────────────────────────────────────────────────
echo "▸ Syncing files to $HOST:$REMOTE…"
tar czf - \
  --exclude='./.git' \
  --exclude='./deploy.env' \
  --exclude='./kronos.env' \
  --exclude='./backups' \
  --exclude='./kronos_backup_*.json' \
  --exclude='./__pycache__' \
  --exclude='./.pytest_cache' \
  --exclude='./data' \
  --exclude='./*.db' \
  --exclude='./*.db-wal' \
  --exclude='./*.db-shm' \
  --exclude='*/__pycache__' \
  --exclude='*/*.pyc' \
  . \
| ssh "$HOST" "mkdir -p $REMOTE && cd $REMOTE && rm -rf backend tests alembic bin && tar xzf - -C $REMOTE"
# The source directories go first: tar only adds and overwrites, so a file deleted from the repo
# would stay on the host and the image's test stage would still run it. Host-only files (.env,
# compose overrides) live outside them and are kept.
echo "✓ Files synced"

# ── 3. rebuild image + force-recreate container ───────────────────────────────
# --build     : rebuilds the image from the synced source
# --force-recreate : replaces the running container even if the image tag
#               didn't change (fixes the "old version still running" problem)
echo "▸ Rebuilding image and recreating container on remote…"
ssh "$HOST" bash <<REMOTE
  set -euo pipefail
  cd "$REMOTE"
  docker compose up -d --build --force-recreate
  docker image prune -f > /dev/null
REMOTE
echo "✓ Container recreated"

# ── 4. verify the new container is healthy ────────────────────────────────────
echo "▸ Waiting for health check…"
for i in $(seq 1 12); do
  STATUS=$(ssh "$HOST" "docker inspect --format='{{.State.Health.Status}}' $CONTAINER 2>/dev/null || echo 'starting'")
  if [[ "$STATUS" == "healthy" ]]; then
    echo "✓ Container is healthy"
    break
  fi
  if [[ "$i" -eq 12 ]]; then
    # Exit non-zero: a deploy that ends "⚠ … exit 0" reads as a success to
    # anyone (or anything) that only looks at the exit code.
    echo "✗  Container did not reach healthy state after 60 s — check: ssh $HOST docker logs $CONTAINER" >&2
    exit 1
  fi
  sleep 5
done

# ── 5. smoke test the live URL ────────────────────────────────────────────────
# /healthz only proves the process is up. bin/smoke.py GETs the page, the static
# bundle and every read endpoint the UI uses, through NPM — GET-only, so safe on
# real data — and fails if a 404 control route answers anything but 404.
echo "▸ Smoke-testing $URL…"
if ! command -v python &>/dev/null; then
  echo "✗  python is not on PATH — smoke test SKIPPED. Deploy is UNVERIFIED." >&2
  exit 1
fi
# With the sign-in on, DEPLOY_TOKEN opens the door for the checks, and --expect-auth proves
# that the door is locked for everybody else.
SMOKE_FLAGS=()
if [[ -n "${DEPLOY_TOKEN:-}" ]]; then SMOKE_FLAGS+=(--expect-auth); fi
if ! KRONOS_SMOKE_TOKEN="${DEPLOY_TOKEN:-}" python bin/smoke.py ${SMOKE_FLAGS[@]+"${SMOKE_FLAGS[@]}"} "$URL"; then
  echo "✗  Smoke test FAILED — the new container is live but broken. Check: ssh $HOST docker logs $CONTAINER" >&2
  exit 1
fi
# The CLI's own GET-only report: every read `bin/kronos.py` relies on, with its shape,
# against the deployed API — so a deploy that breaks the agent's commands is caught here.
if ! KRONOS_LOCAL_URL="$URL" KRONOS_LOCAL_TOKEN="${DEPLOY_TOKEN:-}" python bin/kronos.py check; then
  echo "✗  kronos check FAILED — the CLI's reads do not work against $URL" >&2
  exit 1
fi

# ── done ──────────────────────────────────────────────────────────────────────
echo ""
echo "🚀  $URL"
