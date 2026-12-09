#!/bin/sh
# Start command for Render's free plan (see render.yaml): free instances have no
# pre-deploy step and no background workers, so one service does all three jobs.
set -e

# 1. Database migrations, as the schema owner (MIGRATION_DATABASE_URL).
alembic upgrade head

# 2. One Celery worker in the background, restarted if it ever exits.
#    --pool=solo keeps it to a single process to fit in 512 MB.
(
  while true; do
    celery -A app.workers.celery_app.celery_app worker --loglevel=INFO --pool=solo --concurrency=1 || true
    echo "Celery worker exited, restarting in 5 seconds"
    sleep 5
  done
) &

# 3. The API.
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
  --proxy-headers --forwarded-allow-ips='*' --no-server-header
