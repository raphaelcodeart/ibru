"""Public registration and the client's own area."""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Client
from app.routes.auth import hasher
from app.services import clients as svc
from app.services import core, portal, wallet
from app.web import (Page, client_ip, current_client, flash, login_throttled, password_login_on, recently_logged_in,
                     redirect, refresh_session, render, start_session)

router = APIRouter()


@router.get("/registrati")
def register_page(request: Request):
    """With Mamify there is nothing separate to do: the first "Entra con Mamify" creates
    the account. The form page exists only with the old password login switched on."""
    if request.session.get("cid"):
        return redirect("/area")
    if not password_login_on():
        return redirect("/login")
    return render(request, "registrati.html", form={})


def _password_login_required():
    if not password_login_on():
        raise HTTPException(404, "Pagina non trovata")


REG_FIELDS = ("first_name", "last_name", "email", "phone")


@router.post("/registrati", dependencies=[Depends(_password_login_required)])
async def register(request: Request, db: Session = Depends(get_db)):
    """Old registration with email + password (only with CLIENT_PASSWORD_LOGIN on)."""
    form = await request.form()
    ip = client_ip(request)
    values = {f: str(form.get(f, "")) for f in REG_FIELDS}
    password, confirm = str(form.get("password", "")), str(form.get("confirm", ""))

    def fail(msg: str):
        return render(request, "registrati.html", form=values, error=msg)

    if form.get("website"):  # honeypot: humans never fill it
        return redirect("/login")
    if login_throttled(f"reg:{ip}", limit=5, window=3600):
        return fail("Troppe registrazioni da questa connessione. Riprova più tardi.")
    if len(password) > 256:
        return fail("Password troppo lunga (massimo 256 caratteri)")
    if len(password) < svc.MIN_PASSWORD:
        return fail(f"La password deve avere almeno {svc.MIN_PASSWORD} caratteri")
    if password != confirm:
        return fail("Le due password non coincidono")
    if form.get("privacy") != "1":
        return fail("Per registrarti devi accettare il trattamento dei dati personali")
    try:
        client = svc.register(db, svc.ClientInput(**values), password_hash=hasher.hash(password), ip=ip)
        db.commit()
    except svc.ClientError as exc:
        db.rollback()
        return fail(str(exc))
    except IntegrityError:
        db.rollback()
        if db.scalar(select(Client.id).where(func.lower(Client.email) == values["email"].strip().lower())):
            return fail("Email già registrata: accedi con le tue credenziali")
        return fail("Registrazione non riuscita per un conflitto momentaneo: riprova")
    start_session(request, client)
    flash(request, "Registrazione completata. Ti assegneremo le IBRU a breve.")
    return redirect("/area")


def _area(request: Request, db: Session, client: Client, template: str, section: str, **extra):
    from app.services import charts
    s = portal.summary(db, client)
    spark = charts.line([charts.Point(m.period.strftime("%m/%y"), m.amount_cents) for m in s.my_months],
                        width=420, height=110, pad=8, zero=True)
    w = wallet.for_client(db, client)
    return render(request, template, client=client, s=s, section=section, spark=spark, w=w,
                  months_p=Page(request, list(reversed(s.months)), param="p", per=12, anchor="mesi"),
                  recent=[t for t in w.tx if t.amount_cents is not None or t.units is not None][:6],
                  bars=portal.bar_chart(s.my_months), line=portal.line_chart(s.months), **extra)


@router.get("/area")
def area(request: Request, client: Client = Depends(current_client), db: Session = Depends(get_db)):
    return _area(request, db, client, "area/panoramica.html", "panoramica")


@router.get("/area/distribuzioni")
def area_distributions(request: Request, client: Client = Depends(current_client), db: Session = Depends(get_db)):
    return _area(request, db, client, "area/distribuzioni.html", "distribuzioni")


@router.get("/area/wallet")
def area_wallet(request: Request, client: Client = Depends(current_client), db: Session = Depends(get_db)):
    w = wallet.for_client(db, client)
    s = portal.summary(db, client)
    return render(request, "area/wallet.html", client=client, s=s, w=w, section="wallet",
                  txs=Page(request, [t for t in w.tx if t.amount_cents is not None or t.units is not None],
                           per=25, anchor="transazioni"))


@router.get("/area/wallet.xlsx")
def area_wallet_xlsx(client: Client = Depends(current_client), db: Session = Depends(get_db)):
    from app.services import export
    from app.services.export import Col
    w = wallet.for_client(db, client)
    rows = [[t.at, t.label, t.description, t.amount_cents, t.balance_cents if t.amount_cents is not None else None,
             t.units, t.units_after] for t in w.tx]
    info = [("Cliente", client.display_name), ("Codice", client.code), ("IBRU", w.units),
            ("Saldo da ricevere", (w.balance_cents, "euro")), ("Ricevuto in totale", (w.earned_cents, "euro")),
            ("Già pagato", (w.paid_cents, "euro"))]
    cols = [Col("Data", "datetime"), Col("Tipo"), Col("Descrizione", width=50), Col("Importo", "euro"),
            Col("Saldo dopo", "euro"), Col("IBRU", "int"), Col("IBRU dopo", "int")]
    return export.response(f"ibru-{client.code}-wallet.xlsx", [("Wallet", cols, rows)], info)


@router.get("/area/estratto")
def area_statement(request: Request, client: Client = Depends(current_client), db: Session = Depends(get_db)):
    from datetime import date
    w = wallet.for_client(db, client)
    s = portal.summary(db, client)
    return render(request, "area/estratto.html", client=client, s=s, w=w, section="estratto", today=date.today(),
                  txs=[t for t in reversed(w.tx) if t.amount_cents is not None])


@router.get("/area/pagamenti")
def area_payouts_old():
    return redirect("/area/wallet")


@router.get("/area/profilo")
def area_profile(request: Request, client: Client = Depends(current_client), db: Session = Depends(get_db)):
    return _area(request, db, client, "area/profilo.html", "profilo", fresh_login=recently_logged_in(request))


@router.post("/area/dati")
def area_contacts(request: Request, phone: str = Form(""), iban: str = Form(""), tax_code: str = Form(""),
                  current: str = Form(""), client: Client = Depends(current_client), db: Session = Depends(get_db)):
    from app.services.calc import normalize_iban
    if normalize_iban(iban) != normalize_iban(client.iban or "") and not recently_logged_in(request):
        # The IBAN is where the money goes: whoever changes it must have just logged in
        # (or, with the old password login on, type their password), not just hold an
        # open session (a borrowed phone, a stolen cookie).
        with_password = password_login_on() and client.password_hash
        if with_password and login_throttled(f"iban:{client.id}", limit=5, window=900):
            flash(request, "Troppi tentativi: riprova tra qualche minuto", "err")
            return redirect("/area/profilo")
        if not (with_password and current and hasher.verify(current[:256], client.password_hash)):
            flash(request, "Per cambiare l'IBAN inserisci la tua password attuale" if with_password else
                  "Per sicurezza, prima di cambiare l'IBAN accedi di nuovo con Mamify "
                  "(pulsante «Conferma con Mamify» qui sotto).", "err")
            return redirect("/area/profilo")
    try:
        changed = svc.update_own_contacts(db, client, phone=phone, iban=iban, tax_code=tax_code, ip=client_ip(request))
        db.commit()
        flash(request, "Dati aggiornati" + (": i prossimi bonifici useranno il nuovo IBAN" if "iban" in changed else "")
              if changed else "Nessuna modifica")
    except svc.ClientError as exc:
        db.rollback()
        flash(request, str(exc), "err")
    return redirect("/area/profilo")


@router.post("/area/password", dependencies=[Depends(_password_login_required)])
def area_password(request: Request, current: str = Form(""), new: str = Form(""), confirm: str = Form(""),
                  client: Client = Depends(current_client), db: Session = Depends(get_db)):
    if not client.password_hash:
        flash(request, "Entri con Mamify: la password è quella del tuo account Mamify", "err")
    elif login_throttled(f"pw:{client.id}", limit=5, window=900):
        flash(request, "Troppi tentativi: riprova tra qualche minuto", "err")
    elif not hasher.verify(current[:256], client.password_hash):
        flash(request, "La password attuale non è corretta", "err")
    elif len(new) < svc.MIN_PASSWORD or len(new) > 256:
        flash(request, f"La nuova password deve avere almeno {svc.MIN_PASSWORD} caratteri", "err")
    elif new != confirm:
        flash(request, "Le due password non coincidono", "err")
    else:
        client.password_hash = hasher.hash(new)
        core.audit(db, None, "cliente.password", "client", client.id, ip=client_ip(request))
        db.commit()
        refresh_session(request, client)
        flash(request, "Password aggiornata")
    return redirect("/area/profilo")
