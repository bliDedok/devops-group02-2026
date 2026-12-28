#!/usr/bin/env bash
# Only run on a fresh, single-use hosted runner. Do not use the student's .env.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${GITHUB_ACTIONS:-}" != true || -e .env || -e deployments/.env ]]; then
  echo "This check needs a clean GitHub Actions workspace." >&2
  exit 1
fi
: "${IMAGE_PREFIX:?Missing image prefix}" "${IMAGE_TAG:?Missing image tag}"
umask 077
export POSTGRES_USER=ope_runner POSTGRES_DB=ope_check FRONTEND_PORT=8081
POSTGRES_PASSWORD=$(openssl rand -hex 24)
export POSTGRES_PASSWORD
printf '::add-mask::%s\n' "$POSTGRES_PASSWORD"
printf 'METRICS_ENABLED=true\nMETRICS_PREFIX=ope_\n' > .env
compose=(docker compose -p "ope-ci-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
         -f deployments/docker-compose.yml -f deployments/compose.images.yml)
trap 'rm -f .env' EXIT
"${compose[@]}" config --quiet
"${compose[@]}" up -d --wait --wait-timeout 120 postgres redis
"${compose[@]}" run --rm --no-deps --pull never api node src/db/migrate.js
"${compose[@]}" up -d --no-build --pull never --wait --wait-timeout 150
"${compose[@]}" ps
node scripts/check-order.mjs
