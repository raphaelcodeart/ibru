import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Client, Payout, User
from app.services import core, payouts
from app.web import Page, admin_user, client_ip, current_user, flash, redirect, render, SafeCsv

router = APIRouter(prefix="/pagamenti")


@router.get("")
def page(request: Request, dq: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    due = payouts.due_list(db)
    history = db.scalars(select(Payout).order_by(Payout.paid_on.desc(), Payout.id.desc())).all()
    done = [p for p in history if p.status == "ESEGUITO"]
    first_of_month = date.today().replace(day=1)
    pstats = {
        "due_count": len(due),
        "ready": sum(1 for d in due if d.iban_ok),
        "ready_cents": sum(d.balance_cents for d in due if d.iban_ok),
        "no_iban": sum(1 for d in due if not d.iban_ok),
        "no_iban_cents": sum(d.balance_cents for d in due if not d.iban_ok),
        "paid_total": int(db.scalar(select(func.coalesce(func.sum(Payout.amount_cents), 0))
                                    .where(Payout.status == "ESEGUITO")) or 0),
        "paid_month": int(db.scalar(select(func.coalesce(func.sum(Payout.amount_cents), 0))
                                    .where(Payout.status == "ESEGUITO", Payout.paid_on >= first_of_month)) or 0),
        "last": done[0] if done else None,
        "max_due": max((d.balance_cents for d in due), default=0),
    }
    shown = due
    if dq.strip():
        needle = dq.strip().lower()
        shown = [d for d in due if needle in d.client.display_name.lower() or needle in d.client.code.lower()]
    return render(request, "pagamenti/index.html", user, due=due, today=date.today(), ps=pstats, dq=dq,
                  due_p=Page(request, shown, param="pd", per=50, anchor="da-pagare"),
                  history=Page(request, history, param="ph", per=30, anchor="storico"),
                  total=sum(d.balance_cents for d in due),
                  threshold=core.get_int_setting(db, "min_payout_cents"),
                  company_ready=bool(core.get_setting(db, "company_name") and core.get_setting(db, "company_iban")))


@router.get("/da-pagare.csv")
def due_csv(user: User = Depends(current_user), db: Session = Depends(get_db)):
    buf = io.StringIO()
    w = SafeCsv(buf, delimiter=";")
    w.writerow(["codice", "beneficiario", "iban", "importo", "causale", "iban_valido"])
    reason = core.get_setting(db, "payment_reason")
    for d in payouts.due_list(db):
        w.writerow([d.client.code, d.client.display_name, d.client.iban,
                    f"{d.balance_cents / 100:.2f}".replace(".", ","), f"{reason} {d.client.code}",
                    "sì" if d.iban_ok else "no"])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="ibru-da-pagare-{date.today():%Y%m%d}.csv"'})


@router.get("/da-pagare.xlsx")
def due_xlsx(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.services import export
    from app.services.export import Col
    reason = core.get_setting(db, "payment_reason")
    rows = [[d.client.code, d.client.display_name, d.client.iban, d.balance_cents, f"{reason} {d.client.code}",
             "sì" if d.iban_ok else "NO"] for d in payouts.due_list(db)]
    hist = db.scalars(select(Payout).order_by(Payout.id.desc())).all()
    return export.response(f"ibru-pagamenti-{export.today_tag()}.xlsx", [
        ("Da pagare", [Col("Codice"), Col("Beneficiario"), Col("IBAN", width=32), Col("Importo", "euro"),
                       Col("Causale", width=36), Col("IBAN valido")], rows),
        ("Storico pagamenti", [Col("Data", "date"), Col("Codice"), Col("Cliente"), Col("Importo", "euro"),
                               Col("Metodo"), Col("Riferimento"), Col("IBAN", width=32), Col("Stato")],
         [[p.paid_on, p.client.code, p.client.display_name, p.amount_cents, p.method.lower(), p.reference, p.iban,
           p.status.lower()] for p in hist]),
    ])


@router.post("/sepa.xml")
def sepa(request: Request, execution_date: date = Form(...), user: User = Depends(admin_user),
         db: Session = Depends(get_db)):
    try:
        xml = payouts.sepa_xml(db, payouts.due_list(db), execution_date)
    except payouts.PayoutError as exc:
        flash(request, str(exc), "err")
        return redirect("/pagamenti")
    core.audit(db, user.id, "pagamenti.sepa", "payout", "", ip=client_ip(request), data=execution_date.isoformat())
    db.commit()
    return Response(xml, media_type="application/xml", headers={
        "Content-Disposition": f'attachment; filename="ibru-sepa-{execution_date:%Y%m%d}.xml"'})


@router.post("/segna-pagati")
async def mark_paid(request: Request, paid_on: date = Form(...), reference: str = Form(""),
                    user: User = Depends(admin_user), db: Session = Depends(get_db)):
    form = await request.form()
    ids = {int(x) for x in form.getlist("client") if str(x).isdigit()}
    if not ids:
        flash(request, "Seleziona almeno un cliente", "err")
        return redirect("/pagamenti")
    due = {d.client.id: d for d in payouts.due_list(db)}
    done, total = 0, 0
    try:
        for cid in sorted(ids):
            d = due.get(cid)
            if not d:
                continue
            payouts.register(db, d.client, amount_cents=d.balance_cents, paid_on=paid_on, method="BONIFICO",
                             reference=reference, note="Pagamento in blocco", user_id=user.id, ip=client_ip(request))
            done += 1
            total += d.balance_cents
        db.commit()
    except payouts.PayoutError as exc:
        db.rollback()
        flash(request, f"Nessun pagamento registrato: {exc}", "err")
        return redirect("/pagamenti")
    from app.services.calc import format_euro
    flash(request, f"Registrati {done} pagamenti per {format_euro(total)}")
    return redirect("/pagamenti")


@router.post("/{payout_id}/annulla")
def cancel(payout_id: int, request: Request, reason: str = Form(""), user: User = Depends(admin_user),
           db: Session = Depends(get_db)):
    p = db.get(Payout, payout_id)
    if not p:
        raise HTTPException(404, "Pagamento non trovato")
    try:
        payouts.cancel(db, p, reason=reason, user_id=user.id, ip=client_ip(request))
        db.commit()
        flash(request, "Pagamento annullato: l'importo torna nel saldo del cliente")
    except payouts.PayoutError as exc:
        db.rollback()
        flash(request, str(exc), "err")
    back = request.headers.get("referer", "")
    return redirect(f"/clienti/{p.client_id}" if "/clienti/" in back else "/pagamenti")


__all__ = ["router", "Client"]
