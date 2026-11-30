#!/usr/bin/env bash
# Deletes ALL business data (clients, IBRU, distributions, payments, audit log),
# keeping users and settings. Use it to remove the demo data before going live.
# A backup is taken first.  Usage: scripts/clear-data.sh --yes
set -euo pipefail
cd "$(dirname "$0")/.."
[ "${1:-}" = "--yes" ] || { echo "Cancella tutti i dati di IBRU (non utenti e impostazioni). Rilancia con --yes"; exit 1; }
./scripts/backup.sh
docker compose exec -T db psql -U ibru -d ibru -v ON_ERROR_STOP=1 -c \
  "TRUNCATE ledger_entries, payouts, distribution_lines, distributions, unit_assignments, clients, audit_log RESTART IDENTITY;"
echo "==> dati cancellati"
