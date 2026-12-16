#!/bin/bash
set -e

if [ "${ROLE:-all}" = "trader" ] || [ "${ROLE:-all}" = "gateway" ]; then
  # Миграции делает только api (одновременный alembic из двух контейнеров опасен).
  # trader и шлюз бирж ждут, пока схема догонит их код.
  echo "Waiting for database migrations (run by api)..."
  for i in $(seq 1 90); do
    head=$(alembic heads 2>/dev/null | awk '{print $1}' | head -1)
    cur=$(alembic current 2>/dev/null | awk '{print $1}' | tail -1)
    if [ -n "$head" ] && [ "$head" = "$cur" ]; then
      echo "Schema at $cur"
      break
    fi
    if [ "$i" = 90 ]; then
      echo "Schema not migrated after 3 min (current=$cur head=$head)"; exit 1
    fi
    sleep 2
  done
else
  echo "Running database migrations..."
  alembic upgrade head
fi

echo "Starting application (ROLE=${ROLE:-all})..."
exec "$@"
