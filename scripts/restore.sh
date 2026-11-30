#!/usr/bin/env bash
# Ripristina un backup (backups/ibru_*.sql.gz creato da scripts/backup.sh) nel database IBRU.
# SOSTITUISCE tutti i dati attuali. Prima fa comunque un backup dello stato attuale.
# Usage: scripts/restore.sh backups/ibru_AAAAMMGGTHHMMSSZ.sql.gz --yes
set -euo pipefail
cd "$(dirname "$0")/.."
f="${1:-}"
[ -f "$f" ] && [ "${2:-}" = "--yes" ] || { echo "Uso: scripts/restore.sh <file.sql.gz> --yes  (sostituisce TUTTI i dati)"; exit 1; }
db="${TARGET_DB:-ibru}"   # TARGET_DB solo per prove su un database di test
if [ "$db" = "ibru" ]; then
  docker compose exec -T db psql -U ibru -d ibru -tAc "select 1 from alembic_version" >/dev/null 2>&1 && ./scripts/backup.sh || true
  docker compose stop app
fi
docker compose exec -T -e PGOPTIONS=--client-min-messages=warning db psql -U ibru -d "$db" -v ON_ERROR_STOP=1 -qc \
  "DROP SCHEMA public CASCADE; CREATE SCHEMA public AUTHORIZATION ibru;"
gunzip -c "$f" | grep -v '^\\\(un\)\?restrict ' | docker compose exec -T -e PGOPTIONS=--client-min-messages=warning db psql -U ibru -d "$db" -v ON_ERROR_STOP=1 -q >/dev/null
[ "$db" = "ibru" ] && docker compose up -d app
echo "==> ripristinato $f in $db"
