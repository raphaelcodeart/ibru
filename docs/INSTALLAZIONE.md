# IBRU: installazione su un nuovo server

Guida completa per installare IBRU da zero, oppure spostarlo su un altro server portando i dati.
Tempo: 20-30 minuti. Tutti i comandi si lanciano come `root`.

## Come è fatta l'installazione

```
Internet ──HTTPS──> Caddy (host, porte 80/443, certificati automatici)
                      │  /etc/caddy/sites/ibru.caddy
                      ▼
               127.0.0.1:8601  (mai esposta all'esterno)
                      │
        ┌─────────────┴──────────── docker compose, progetto "ibru" (/opt/ibru)
        │  ibru-app-1  FastAPI + uvicorn (Python 3.12), container read-only
        │              all'avvio applica le migrazioni Alembic, poi parte
        │  ibru-db-1   PostgreSQL 16, volume "ibru_db_data", solo rete interna
        └──────────────────────────────────────────────
cron 02:45  scripts/backup.sh  ->  /opt/ibru/backups/ibru_*.sql.gz (30 giorni)
```

| Cosa | Dove |
|---|---|
| Codice | `/opt/ibru` (questo repository) |
| Segreti | `/opt/ibru/.env` (MAI su git; modello in `.env.example`) |
| Dati | volume Docker `ibru_db_data` (database `ibru`, utente `ibru`) |
| Backup | `/opt/ibru/backups/` (MAI su git) |
| Sito | `/etc/caddy/sites/ibru.caddy` (modello in `deploy/ibru.caddy`) |
| Cron | crontab di root (modello in `deploy/crontab.txt`) |
| Struttura database | `db/schema.sql` (solo schema, nessun dato) |

## 1. Requisiti del server

- Linux (Ubuntu/Debian), 1 CPU e 1 GB di RAM bastano (i container hanno un limite di 256 MB ciascuno).
- Docker Engine con il plugin `docker compose`.
- Caddy installato sull'host come reverse proxy (porte 80 e 443 libere).
- `git`, `curl`, `openssl`.
- Un record DNS **A** del dominio (es. `ibruapp.mamify.ai`) che punta all'IP del nuovo server.

```bash
# Docker (script ufficiale)
curl -fsSL https://get.docker.com | sh
# Caddy (Debian/Ubuntu)
apt install -y debian-keyring debian-archive-keyring apt-transport-https curl gnupg git openssl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
apt update && apt install -y caddy
```

## 2. Scaricare il codice

Il repository è `github.com/raphaelcodeart/ibru`. Se è privato serve una chiave di accesso:

```bash
ssh-keygen -t ed25519 -N "" -C "ibru-deploy" -f /root/.ssh/ibru_deploy
cat /root/.ssh/ibru_deploy.pub
# -> GitHub › repository › Settings › Deploy keys › Add deploy key
#    (spuntare "Allow write access" solo se da questo server si faranno anche push)
cat >> /root/.ssh/config <<'EOF'

Host github-ibru
  HostName github.com
  User git
  IdentityFile /root/.ssh/ibru_deploy
  IdentitiesOnly yes
EOF
chmod 600 /root/.ssh/config
git clone git@github-ibru:raphaelcodeart/ibru.git /opt/ibru
```

## 3. Creare il file .env

```bash
cd /opt/ibru
cp .env.example .env && chmod 600 .env
sed -i "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(openssl rand -hex 24)|" .env
sed -i "s|^SESSION_SECRET=.*|SESSION_SECRET=$(openssl rand -hex 32)|" .env
```

- `POSTGRES_PASSWORD`: password del database. Va decisa **prima** del primo avvio: Postgres la
  registra solo quando crea il volume. Se la si cambia dopo, va cambiata anche dentro il database
  (`ALTER USER ibru PASSWORD '...'`).
- `SESSION_SECRET`: firma i cookie di sessione. Se cambia, tutti devono rifare il login (nessun dato perso).
- `COOKIE_SECURE=true` sempre in produzione (dietro HTTPS).

Se si sta **spostando** IBRU da un altro server si può copiare il vecchio `.env`: cambia poco, perché i
dati si importano dal backup (punto 6) e il backup non dipende dalla password.

## 4. Avviare i container

```bash
cd /opt/ibru
docker compose up -d --build
docker compose ps                 # entrambi "healthy" dopo ~30 secondi
curl -s http://127.0.0.1:8601/health   # -> ok
```

Al primo avvio l'app crea tutte le tabelle con Alembic (`alembic upgrade head`): non serve caricare
`db/schema.sql` a mano.

**Porta occupata?** Se `8601` è già usata sul server, cambiarla in `docker-compose.yml`
(`"127.0.0.1:<porta>:8000"`) e nel file di Caddy.

## 5. Pubblicare il sito con Caddy

```bash
cp /opt/ibru/deploy/ibru.caddy /etc/caddy/sites/ibru.caddy   # cambiare il dominio se serve
# /etc/caddy/Caddyfile deve contenere:   import /etc/caddy/sites/*.caddy
caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy
curl -sI https://ibruapp.mamify.ai/ | head -1             # 303 = rimanda al login: tutto ok
```

Caddy ottiene il certificato HTTPS da solo appena il DNS punta al server.

## 6. Dati: installazione nuova OPPURE trasloco

### A) Installazione nuova (database vuoto)
Creare l'amministratore. La password viene mostrata **una volta sola**:
```bash
docker compose exec app python -m app.cli create-admin --email tua@email.it --name "Nome Cognome"
```

### B) Trasloco da un altro server (portare tutti i dati)
Sul **vecchio** server:
```bash
cd /opt/ibru && scripts/backup.sh          # stampa il nome del file, es. backups/ibru_2026...Z.sql.gz
scp backups/ibru_<data>.sql.gz root@<NUOVO_IP>:/opt/ibru/backups/
```
Sul **nuovo** server (dopo il punto 4):
```bash
cd /opt/ibru && scripts/restore.sh backups/ibru_<data>.sql.gz --yes
```
`restore.sh` ferma l'app, sostituisce l'intero database con il backup e la riavvia.
Gli amministratori e le loro password arrivano dal backup: non serve `create-admin`.
Quando il nuovo server funziona, spostare il DNS e spegnere il vecchio (prima un ultimo backup).

## 7. Backup automatico

```bash
mkdir -p /opt/ibru/backups
(crontab -l 2>/dev/null; cat /opt/ibru/deploy/crontab.txt) | crontab -
crontab -l | grep ibru
```
Ogni notte alle 02:45 viene creato `backups/ibru_<data>.sql.gz`; quelli più vecchi di 30 giorni
vengono cancellati. **Consiglio:** copiare i backup anche fuori dal server (un altro server, uno storage),
perché se il server si rompe si perdono insieme al database.

## 8. Controlli finali

```bash
docker compose ps                                   # app e db "healthy"
docker compose logs --tail=50 app                   # nessun errore
curl -sI https://<dominio>/ | head -1               # HTTP/2 303
scripts/backup.sh && ls -l backups | tail -2        # il backup funziona
```
Poi da browser: login admin, apertura di Impostazioni, e una registrazione di prova su `/registrati`
(da cancellare dopo, o da evitare se il database è già in uso).

## Operazioni di tutti i giorni

| Cosa | Comando (da `/opt/ibru`) |
|---|---|
| Aggiornare il codice | `git pull && docker compose up -d --build` |
| Log dell'app | `docker compose logs -f app` |
| Riavviare | `docker compose restart app` |
| Backup subito | `scripts/backup.sh` |
| Ripristinare un backup | `scripts/restore.sh backups/<file>.sql.gz --yes` |
| Password admin dimenticata | `docker compose exec app python -m app.cli reset-password --email <email>` |
| Nuovo amministratore | `docker compose exec app python -m app.cli create-admin --email <email> --name "<nome>"` |
| Cancellare tutti i dati (non gli utenti) | `scripts/clear-data.sh --yes` (fa prima un backup) |
| Aggiornare `db/schema.sql` dopo una migrazione | `scripts/dump-schema.sh` e poi commit |
| Entrare nel database | `docker compose exec db psql -U ibru -d ibru` |

### Test automatici
Usano un database separato `ibru_test` che viene svuotato; non toccano mai i dati veri.
```bash
docker compose exec db psql -U ibru -d postgres -c "create database ibru_test"   # solo la prima volta
PW=$(grep ^POSTGRES_PASSWORD .env | cut -d= -f2-)
docker compose run --rm --no-deps -e TEST_DATABASE_URL=postgresql+psycopg://ibru:$PW@db:5432/ibru_test \
  app python -m pytest -q -p no:cacheprovider tests
```

## Il database

Tabelle (dettaglio completo in `db/schema.sql`, modelli in `app/models.py`):

| Tabella | Contenuto |
|---|---|
| `users` | amministratori e utenti in sola lettura (`role` admin/viewer) |
| `clients` | clienti: anagrafica, IBAN, perdita TenTrade, accesso all'area cliente |
| `unit_assignments` | assegnazioni e rettifiche di IBRU a un cliente (mai modificate, solo aggiunte) |
| `distributions` | distribuzioni mensili: utile, valore per IBRU, stato bozza/confermata/annullata |
| `distribution_lines` | quanto spetta a ogni cliente in ogni distribuzione |
| `ledger_entries` | movimenti del conto di ogni cliente (accrediti, pagamenti, storni) |
| `payouts` | pagamenti (bonifici, file SEPA) |
| `settings` | impostazioni (valore nominale IBRU, pagamento minimo, dati azienda per il SEPA) |
| `audit_log` | registro di ogni operazione |
| `alembic_version` | versione delle migrazioni applicate |

Regole che non vanno mai violate: gli importi sono in **centesimi** (interi, mai decimali), i
movimenti non si modificano né si cancellano (le correzioni sono nuovi movimenti di storno o rettifica),
e il saldo di un cliente si **calcola** sempre dai movimenti, non è salvato in una colonna.

### `db/schema.sql`
È il modello della struttura: tutte le tabelle, gli indici e i vincoli, senza nessun dato. Serve come
riferimento e per ricreare la struttura a mano su un PostgreSQL vuoto
(`psql -U ibru -d ibru -f db/schema.sql`). Normalmente non serve, perché l'app crea la struttura da sola
con Alembic. Va rigenerato con `scripts/dump-schema.sh` ogni volta che si aggiunge una migrazione.

## Problemi comuni

- **App non "healthy"**: `docker compose logs app`. Spesso è `.env` mancante o con la password sbagliata
  rispetto a quella con cui è stato creato il volume del database.
- **"password authentication failed"** dopo aver cambiato `POSTGRES_PASSWORD`: rimettere la vecchia,
  oppure `docker compose exec db psql -U ibru -d ibru -c "ALTER USER ibru PASSWORD '<nuova>'"`.
- **Il sito non risponde in HTTPS**: il DNS non punta ancora al server, oppure 80/443 sono chiuse
  nel firewall. `journalctl -u caddy --since "10 min ago"`.
- **Login bloccato**: dopo 5 password sbagliate l'account si blocca per 15 minuti. `reset-password` sblocca subito.
- **Errore di migrazione all'avvio** dopo un restore: il backup viene da una versione del codice più
  nuova di quella installata. Fare `git pull` e ricostruire.
