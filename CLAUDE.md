# CLAUDE.md: guida per Claude su IBRU

IBRU è la webapp di **revenue sharing** per i clienti che hanno perso soldi con TenTrade: ricevono IBRU
gratuitamente e ogni mese l'utile viene diviso tra tutte le IBRU. Gestisce soldi veri: lavorare con cautela.
L'utente parla italiano: rispondere in italiano, in modo semplice e non tecnico.

## Dove sta cosa
- Produzione: `/opt/ibru`, https://ibruapp.mamify.ai, container `ibru-app-1` + `ibru-db-1`, app su 127.0.0.1:8601,
  Caddy in `/etc/caddy/sites/ibru.caddy`, backup ogni notte alle 02:45 in `/opt/ibru/backups`.
- Repository: `github.com/raphaelcodeart/ibru`; push tramite la deploy key `/root/.ssh/ibru_deploy`
  (host alias `github-ibru` in `/root/.ssh/config`).
- Panoramica funzioni: `README.md`. Installazione e trasloco: `docs/INSTALLAZIONE.md`.
- Codice: `app/services/calc.py` (calcoli puri), `app/services/` (logica), `app/routes/` + `app/templates/`
  (web server-side, Jinja, nessuna build JS), `app/models.py` (tabelle), `alembic/versions/` (migrazioni).

## Reinstallare su un altro server (procedura per Claude)
Seguire `docs/INSTALLAZIONE.md` nell'ordine. In sintesi:
1. Controllare: Docker + compose, Caddy, porte 80/443 libere, porta 8601 libera (`ss -ltnp | grep 8601`),
   DNS del dominio che punta al nuovo IP (`dig +short <dominio>`).
2. Deploy key nuova su GitHub (l'utente deve incollarla lui), poi `git clone` in `/opt/ibru`.
3. `.env` da `.env.example` con segreti generati da `openssl rand` e `chmod 600`. Mai stampare i segreti
   nell'output, mai metterli su git.
4. `docker compose up -d --build`, attendere che i container siano "healthy", `curl 127.0.0.1:8601/health`.
5. Copiare `deploy/ibru.caddy` in `/etc/caddy/sites/`, `caddy validate` e poi `systemctl reload caddy`.
   Non toccare i file di Caddy degli altri siti.
6. Dati: per un trasloco usare `scripts/restore.sh <backup> --yes`; per un'installazione nuova usare
   `python -m app.cli create-admin`. La password stampata va data all'utente.
7. Installare il cron da `deploy/crontab.txt` e lanciare `scripts/backup.sh` una volta per provarlo.
8. Fare i controlli finali (sezione 8 della guida) e dire all'utente cosa è stato verificato.

## Regole
- **Mai** cancellare o modificare movimenti contabili (`ledger_entries`, `unit_assignments`,
  `distributions` confermate): le correzioni sono sempre nuovi movimenti di storno o rettifica, con un motivo.
- Importi sempre in centesimi interi. Riparto: per difetto al centesimo, e i centesimi avanzati passano
  al mese dopo (`calc.py`, coperto dai test).
- Il saldo dei clienti si calcola dai movimenti e non si salva mai a parte.
- Prima di qualsiasi operazione distruttiva sul database (restore, clear-data, SQL a mano), fare
  `scripts/backup.sh` e chiedere conferma all'utente. `clear-data.sh` e `restore.sh` fanno già un backup da soli.
- Nuova colonna o tabella: migrazione Alembic in `alembic/versions/000N_*.py` (mai `ALTER` a mano in
  produzione), poi `scripts/dump-schema.sh` e commit di `db/schema.sql`.
- Dopo una modifica al codice: test (comando in `docs/INSTALLAZIONE.md`) e poi `docker compose up -d --build`.
  I test usano solo il database `ibru_test`, mai `ibru`.
- Ai clienti non si chiedono codice fiscale o IBAN alla registrazione (l'azienda li conosce già),
  e non si mostrano mai i totali aziendali, solo il valore di 1 IBRU.
- Parole: "revenue sharing", mai "quote". Le azioni importanti dell'admin chiedono sempre una conferma con riepilogo.
- Il simulatore non deve mai scrivere nel database.
- Il sito marketing ibru.mamify.ai è su un altro server: non toccarlo (da qui se ne copia solo lo stile).
- I clienti entrano **solo con il pulsante "Entra con Mamify"** (la prima volta crea l'account; `/registrati` rimanda a `/login`) (OAuth 2.0 + PKCE, `app/services/mamify.py`,
  `app/routes/mamify.py`; indirizzi in `app/config.py`, sovrascrivibili da `.env`). Niente password dei clienti in IBRU:
  il cliente è legato a `clients.mamify_id`; una scheda esistente con la stessa email si collega solo se Mamify dice
  che l'email è confermata. Cambio IBAN solo entro 15 minuti da un accesso Mamify. Gli admin entrano da `/admin`
  con email e password (`python -m app.cli reset-password`). Sul lato Mamify l'indirizzo dell'app va in
  Impostazioni > App > Accedi con Mamify > "Web app autorizzate".
  Diagnosi: pagina admin `/impostazioni/mamify` ("Verifica adesso" apre la pagina di accesso di Mamify come un
  cliente e dice se il blocco è di Mamify, di rete o di IBRU; elenca gli errori `mamify.errore` del registro e
  i campi ricevuti da userinfo all'ultimo accesso riuscito).
- Il vecchio accesso dei clienti con email e password (modulo di registrazione, cambio password, reset dall'admin)
  è ancora nel codice ma **spento**: si riaccende con `CLIENT_PASSWORD_LOGIN=true` nel `.env` e
  `docker compose up -d`. Coperto da `test_old_email_password_login_can_be_switched_back_on`.
- Non c'è un server di posta: l'app non manda email.
- Su git non vanno mai `.env`, `backups/` o dump con dati veri. `db/schema.sql` contiene solo la struttura.
