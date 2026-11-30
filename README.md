# IBRU

Gestione del **revenue sharing IBRU**: IBRU assegnate gratuitamente ai clienti che hanno
subito perdite con TenTrade, e distribuzione mensile degli utili.

- I clienti si registrano da soli su /registrati (nome, cognome, email, telefono facoltativo; partono
  con 0 IBRU) e hanno la loro area su /area: panoramica con grafici, distribuzioni, pagamenti, profilo.
  Ai clienti non vengono mai mostrati i totali aziendali (utile o IBRU totali), solo il valore di 1 IBRU.
- Admin con menu a sinistra: Panoramica (da fare, strumenti rapidi), Statistiche, Clienti, Da assegnare,
  Simulatore (riparto di un importo tra i clienti, calcolo inverso, crea bozza), Distribuzioni, Pagamenti,
  Movimenti wallet (tutte le transazioni, filtri, CSV), Registro, Impostazioni. Scorciatoie: tasto ?.
- Operazioni manuali sul wallet di un cliente (bonifico, accredito manuale, storno) da Movimenti wallet o
  dalla scheda cliente: mai modifiche o cancellazioni, sempre un nuovo movimento con motivo.
- Le azioni importanti chiedono conferma con riepilogo (finestra "Attenzione"). Esportazioni Excel ovunque.
- Area cliente con pulsante WhatsApp (351914313866, messaggio con codice cliente e "Rif. IBRU").
- Il cliente può aggiungere dopo IBAN e codice fiscale dal Profilo (ogni cambio di IBAN finisce nel registro
  e nella scheda admin). Tutte le liste lunghe sono paginate (app/web.py: Page, templates/_pager.html).
- Effetti grafici in app/static/fx.js (comparsa, numeri che contano, inclinazione 3D, grafici animati);
  si spengono con "riduci movimento" e sui dispositivi touch.
- Wallet di ogni cliente (app/services/wallet.py): calcolato dal conto e dai movimenti IBRU, mai salvato a parte.
- Grafica come ibru.mamify.ai (font Archivo/Source Sans 3 serviti in locale, rosso #E4002B);
  sfondo animato di login/registrazione in app/static/auth-bg.js.
- L'amministratore assegna le IBRU dalla scheda del cliente (Panoramica e Clienti › «Da assegnare»
  mostrano chi è in attesa). Resta possibile anche inserire clienti a mano o da CSV con la perdita
  (1 IBRU ogni 500 €, valore modificabile in Impostazioni).
- Ogni mese: utile ÷ IBRU totali = valore per IBRU; ogni cliente riceve IBRU × valore,
  arrotondato per difetto al centesimo. I centesimi avanzati passano al mese dopo.
- La conferma accredita gli importi sul conto IBRU di ogni cliente; i pagamenti (bonifici,
  anche tramite file SEPA pain.001) li scalano. Nulla viene cancellato: le correzioni sono
  movimenti di storno/rettifica, e ogni operazione è nel registro.

## Documentazione
- `docs/INSTALLAZIONE.md` - installazione su un nuovo server, trasloco dei dati, backup e ripristino, problemi comuni
- `CLAUDE.md` - regole e procedura di reinstallazione per Claude
- `db/schema.sql` - struttura del database (solo schema, nessun dato)
- `.env.example`, `deploy/` - modelli di configurazione (segreti, Caddy, cron)

## Struttura
- `app/services/calc.py` - calcoli puri (riparto, importi, IBAN), testati al centesimo
- `app/services/` - clienti/IBRU, distribuzioni, pagamenti, impostazioni e registro
- `app/routes/`, `app/templates/` - interfaccia web (server-side, nessuna build JS)
- `alembic/` - migrazioni del database (applicate all'avvio del container)

## Operazioni
```bash
cd /opt/ibru
docker compose up -d --build                       # dopo una modifica al codice
docker compose exec app python -m app.cli create-admin --email x@y.it --name "Nome"
docker compose exec app python -m app.cli reset-password --email x@y.it   # password admin dimenticata
scripts/backup.sh                                  # backup (anche ogni notte alle 02:45)
scripts/restore.sh backups/<file>.sql.gz --yes     # ripristina un backup (sostituisce tutti i dati)
scripts/clear-data.sh --yes                        # cancella clienti/distribuzioni/pagamenti (es. dati demo)
scripts/dump-schema.sh                             # aggiorna db/schema.sql dopo una migrazione
# test (database separato ibru_test, viene azzerato)
docker compose run --rm --no-deps -e TEST_DATABASE_URL=postgresql+psycopg://ibru:<pw>@db:5432/ibru_test \
  app python -m pytest -q -p no:cacheprovider tests
```
Database proprio (container `ibru-db-1`, volume `ibru_db_data`), app su 127.0.0.1:8601,
pubblicata da Caddy (`/etc/caddy/sites/ibru.caddy`). Dominio:
https://ibruapp.mamify.ai

## Sicurezza (revisione 22/11/2026)
- Sessione: cookie firmato con token HMAC (password + epoca account); "Esci" invalida tutte le sessioni
  dell'account; scadenza per inattività 1 h staff / 2 h clienti.
- Login: blocco 15 min dopo 5 errori (staff e clienti), limite per IP, stesso messaggio per email
  inesistente e password errata.
- Wallet: annullo pagamento, storno, rettifiche IBRU e bozze con lock di riga (niente doppi click);
  lo storno manuale non può superare il saldo; importi max 1 miliardo, niente NaN/esponenti.
- IBAN: il cliente lo cambia solo con la password attuale; cambi degli ultimi 14 giorni evidenziati
  in Pagamenti e nella conferma del file SEPA.
- Export CSV/Excel protetti da formula injection; redirect solo verso percorsi interni.
- Errori sempre come pagina (mai JSON tecnico); 500 registrati nei log del container.
- Container app read-only, senza capability, no-new-privileges; Caddy limita il body a 10 MB.
- Test di sicurezza: tests/test_security.py
