#!/usr/bin/env bash
set -euo pipefail

if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  echo "Docker Engine and the Docker Compose plugin are required." >&2
  exit 1
fi
if [[ ! -f .env ]]; then
  echo "Missing .env. Copy .env.example to .env and configure production secrets first." >&2
  exit 1
fi

mkdir -p backups
docker compose config --quiet
docker compose up -d postgres neo4j redis

echo "Waiting for PostgreSQL health..."
for attempt in $(seq 1 60); do
  if [[ "$(docker compose ps --format json postgres | grep -c 'healthy' || true)" -gt 0 ]]; then
    break
  fi
  if [[ "$attempt" -eq 60 ]]; then
    echo "PostgreSQL did not become healthy. No migration was started." >&2
    exit 1
  fi
  sleep 2
done

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="backups/grag-pre-deploy-$STAMP.sql"
docker compose exec -T postgres sh -lc 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP"
if [[ ! -s "$BACKUP" ]]; then
  echo "Database backup is empty. Deployment stopped." >&2
  exit 1
fi
echo "Database backup created: $BACKUP"

# Apply migrations only after the backup has been verified.
docker compose run --rm api alembic upgrade head
docker compose up -d --build
docker compose ps
echo "Deployment containers started. Verify /api/v1/health and inspect API/worker logs."
