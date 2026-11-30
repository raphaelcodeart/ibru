#!/usr/bin/env bash
# Rigenera db/schema.sql: struttura del database (tabelle, indici, vincoli) SENZA dati,
# più la versione Alembic. Da rilanciare dopo ogni nuova migrazione e committare.
# Usage: scripts/dump-schema.sh
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p db
ver=$(docker compose exec -T db psql -U ibru -d ibru -tAc "select version_num from alembic_version")
{
  echo "-- IBRU: struttura del database (solo schema, nessun dato)."
  echo "-- Generato da scripts/dump-schema.sh il $(date -u +%Y-%m-%dT%H:%MZ), migrazione Alembic: ${ver}"
  echo "-- Riferimento/modello: in un'installazione normale lo schema lo crea Alembic all'avvio."
  echo "-- Uso manuale su database VUOTO: psql -U ibru -d ibru -f db/schema.sql"
  echo
  docker compose exec -T db pg_dump -U ibru -d ibru --schema-only --no-owner --no-privileges \
    | grep -v '^\\\(un\)\?restrict '
  echo
  echo "-- Versione Alembic, così l'app non prova a ricreare le tabelle all'avvio."
  echo "INSERT INTO public.alembic_version (version_num) VALUES ('${ver}');"
} > db/schema.sql
echo "==> db/schema.sql (migrazione ${ver})"
