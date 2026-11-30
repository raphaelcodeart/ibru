#!/usr/bin/env bash
# Daily dump of the IBRU database into /opt/ibru/backups (kept 30 days).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p backups
f="backups/ibru_$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
docker compose exec -T db pg_dump -U ibru ibru | gzip > "$f"
chmod 600 "$f"
find backups -name 'ibru_*.sql.gz' -mtime +30 -delete
echo "==> $f"
