"""Public registration and the client's own area."""

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Client
from app.services import clients as svc
from app.services import portal, wallet
from app.web import Page, client_ip, current_client, flash, recently_logged_in, redirect, render

router = APIRouter()


@router.get("/registrati")
def register_page(request: Request):
    if request.session.get("cid"):
        return redirect("/area")
    return render(request, "registrati.html")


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
                  client: Client = Depends(current_client), db: Session = Depends(get_db)):
    from app.services.calc import normalize_iban
    if normalize_iban(iban) != normalize_iban(client.iban or "") and not recently_logged_in(request):
        # The IBAN is where the money goes: whoever changes it must have just logged in
        # with Mamify, not just hold an open session (a borrowed phone, a stolen cookie).
        flash(request, "Per sicurezza, prima di cambiare l'IBAN accedi di nuovo con Mamify "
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
