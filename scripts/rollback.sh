#!/usr/bin/env bash
# rollback.sh - redeploy the previous known-good image tag.
#
# Safe by default: without --execute this is a DRY RUN that only prints
# the commands it would run. Nothing is changed on the host.
#
# Usage:
#   scripts/rollback.sh [IMAGE_TAG] [--execute]
#
#   IMAGE_TAG   Tag to roll back to. If omitted, read from
#               .previous-image-tag in the project root (written by your
#               deploy step before each release).
#   --execute   Actually run the rollback. Without it, dry-run only.
#
# Environment:
#   IMAGE_NAME  Image repository (default: deployment-monitoring-platform)
#   HEALTH_URL  Health endpoint checked after rollback
#               (default: http://localhost:8000/health)
#
# Procedure:
#   1. Validate the target tag.
#   2. Record the current tag to .last-deployed-tag (for forensics).
#   3. docker compose pull + up -d with IMAGE_TAG=<previous tag>.
#   4. Poll /health with scripts/health_check.py; fail loudly if unhealthy.
set -euo pipefail

IMAGE_NAME="${IMAGE_NAME:-deployment-monitoring-platform}"
HEALTH_URL="${HEALTH_URL:-http://localhost:8000/health}"
EXECUTE=0
TARGET_TAG=""

for arg in "$@"; do
  case "$arg" in
    --execute) EXECUTE=1 ;;
    -h|--help)
      sed -n '2,28p' "$0"
      exit 0
      ;;
    -*) echo "Unknown option: $arg" >&2; exit 2 ;;
    *)
      if [ -n "$TARGET_TAG" ]; then
        echo "Only one IMAGE_TAG may be given." >&2; exit 2
      fi
      TARGET_TAG="$arg"
      ;;
  esac
done

# Resolve the project root from this script's location (no hardcoded paths).
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

if [ -z "$TARGET_TAG" ] && [ -f .previous-image-tag ]; then
  TARGET_TAG="$(tr -d '[:space:]' < .previous-image-tag)"
fi

if [ -z "$TARGET_TAG" ]; then
  echo "ERROR: no rollback tag given and .previous-image-tag not found." >&2
  echo "Usage: scripts/rollback.sh <IMAGE_TAG> [--execute]" >&2
  exit 2
fi

# Only allow sane Docker tag characters; this also blocks shell injection
# through a crafted tag value.
if ! printf '%s' "$TARGET_TAG" | grep -Eq '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$'; then
  echo "ERROR: invalid image tag: $TARGET_TAG" >&2
  exit 2
fi

run() {
  if [ "$EXECUTE" -eq 1 ]; then
    echo "+ $*"
    "$@"
  else
    echo "[dry-run] $*"
  fi
}

echo "Rollback target: ${IMAGE_NAME}:${TARGET_TAG}"
if [ "$EXECUTE" -eq 0 ]; then
  echo "DRY RUN: no changes will be made. Re-run with --execute to apply."
fi

# Step 1: note what is currently deployed, if we recorded it.
if [ -f .last-deployed-tag ]; then
  echo "Currently recorded tag: $(tr -d '[:space:]' < .last-deployed-tag)"
fi

# Step 2: pull and redeploy the previous image via Compose.
if [ "$EXECUTE" -eq 1 ]; then
  echo "+ IMAGE_TAG=$TARGET_TAG docker compose pull app"
  IMAGE_TAG="$TARGET_TAG" docker compose pull app
  echo "+ IMAGE_TAG=$TARGET_TAG docker compose up -d app"
  IMAGE_TAG="$TARGET_TAG" docker compose up -d app
else
  echo "[dry-run] IMAGE_TAG=$TARGET_TAG docker compose pull app"
  echo "[dry-run] IMAGE_TAG=$TARGET_TAG docker compose up -d app"
fi

# Step 3: verify the rolled-back service is actually healthy.
run python3 scripts/health_check.py --url "$HEALTH_URL" --retries 15 --interval 2

# Step 4: record the rollback so the next deploy knows the baseline.
if [ "$EXECUTE" -eq 1 ]; then
  printf '%s\n' "$TARGET_TAG" > .last-deployed-tag
  echo "Rollback complete. Recorded ${IMAGE_NAME}:${TARGET_TAG} in .last-deployed-tag"
else
  echo "[dry-run] would record $TARGET_TAG in .last-deployed-tag"
  echo "Dry run complete. No changes made."
fi
