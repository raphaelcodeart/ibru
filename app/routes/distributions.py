import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Client, Distribution, User
from app.services import distributions as svc
from app.services.calc import MoneyError, format_euro, parse_euro, parse_period, period_label
from app.web import Page, admin_user, current_user, flash, redirect, render, SafeCsv

router = APIRouter(prefix="/distribuzioni")


def _get(db: Session, dist_id: int) -> Distribution:
    d = db.get(Distribution, dist_id)
    if not d:
        raise HTTPException(404, "Distribuzione non trovata")
    return d


@router.get("")
def list_distributions(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.services import dist_view, stats
    rows = db.scalars(select(Distribution).order_by(Distribution.period.desc(), Distribution.id.desc())).all()
    confirmed = sorted((d for d in rows if d.status == "CONFERMATA"), key=lambda d: d.period)
    prev_of = {b.id: a for a, b in zip(confirmed, confirmed[1:])}
    summary = {
        "total": sum(d.distributed_cents for d in confirmed),
        "months": len(confirmed),
        "avg_profit": (sum(d.profit_cents for d in confirmed) // len(confirmed)) if confirmed else 0,
        "best": max(confirmed, key=lambda d: d.distributed_cents, default=None),
        "last": confirmed[-1] if confirmed else None,
        "carry": confirmed[-1].residual_cents if confirmed else 0,
    }
    return render(request, "distribuzioni/list.html", user, rows=Page(request, rows, per=24), prev_of=prev_of, s=summary,
                  ben=dist_view.beneficiaries_by_distribution(db), cal=dist_view.calendar(rows),
                  sr=stats.series(db))


@router.get("/export.xlsx")
def export_all_xlsx(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.services import dist_view, export
    from app.services.export import Col
    rows = db.scalars(select(Distribution).order_by(Distribution.period)).all()
    ben = dist_view.beneficiaries_by_distribution(db)
    return export.response(f"ibru-distribuzioni-{export.today_tag()}.xlsx", [(
        "Distribuzioni",
        [Col("Mese", "date"), Col("Stato"), Col("Utile", "euro"), Col("Resto precedente", "euro"),
         Col("Da distribuire", "euro"), Col("IBRU", "int"), Col("Valore 1 IBRU", "unit"), Col("Beneficiari", "int"),
         Col("Distribuito", "euro"), Col("Resto al mese dopo", "euro"), Col("Nota", width=30)],
        [[d.period, d.status.lower(), d.profit_cents, d.carry_in_cents, d.distributable_cents, d.total_units,
          d.unit_value, ben.get(d.id, 0), d.distributed_cents, d.residual_cents, d.note] for d in rows])])


@router.get("/nuova")
def new_form(request: Request, periodo: str = "", utile: str = "", user: User = Depends(admin_user),
             db: Session = Depends(get_db)):
    today = date.today()
    prev = date(today.year - (today.month == 1), 12 if today.month == 1 else today.month - 1, 1)
    return render(request, "distribuzioni/new.html", user, period=periodo or prev.strftime("%Y-%m"), profit=utile,
                  carry=svc.carry_in_for(db, date(2100, 1, 1)))


@router.post("/nuova")
def create(request: Request, period: str = Form(""), profit: str = Form(""), note: str = Form(""),
           user: User = Depends(admin_user), db: Session = Depends(get_db)):
    try:
        dist = svc.create_draft(db, period=parse_period(period), profit_cents=parse_euro(profit), note=note.strip(),
                                user_id=user.id)
        db.commit()
    except (svc.DistributionError, MoneyError, ValueError) as exc:
        db.rollback()
        return render(request, "distribuzioni/new.html", user, period=period, profit=profit, note=note, error=str(exc),
                      carry=svc.carry_in_for(db, date(2100, 1, 1)))
    flash(request, "Bozza creata: controlla il riparto e conferma")
    return redirect(f"/distribuzioni/{dist.id}")


@router.get("/{dist_id}")
def detail(dist_id: int, request: Request, bq: str = "", nuovi: str = "", user: User = Depends(current_user),
           db: Session = Depends(get_db)):
    d = _get(db, dist_id)
    if d.status == "BOZZA":
        alloc = svc.preview(db, d)
        from app.services import core
        holdings = core.all_holdings(db)
        clients = {c.id: c for c in db.scalars(select(Client).where(Client.id.in_(list(alloc.amounts) or [0])))}
        lines = sorted(((clients[cid], holdings[cid], amt) for cid, amt in alloc.amounts.items()),
                       key=lambda t: (-t[1], t[0].display_name.lower()))
        carry = svc.carry_in_for(db, d.period)
        figures = dict(profit=d.profit_cents, carry=carry, distributable=alloc.distributable_cents,
                       units=alloc.total_units, unit_value=alloc.unit_value, distributed=alloc.distributed_cents,
                       residual=alloc.residual_cents)
    else:
        lines = sorted(((ln.client, ln.units, ln.amount_cents) for ln in d.lines),
                       key=lambda t: (-t[1], t[0].display_name.lower()))
        figures = dict(profit=d.profit_cents, carry=d.carry_in_cents, distributable=d.distributable_cents,
                       units=d.total_units, unit_value=d.unit_value, distributed=d.distributed_cents,
                       residual=d.residual_cents)
    from app.services import dist_view
    latest = svc.last_confirmed(db)
    ins = dist_view.insights(db, d, lines, figures["units"])
    nxt = date(d.period.year + (d.period.month == 12), 1 if d.period.month == 12 else d.period.month + 1, 1)
    shown = ins.lines
    if bq.strip():
        needle = bq.strip().lower()
        shown = [ln for ln in shown if needle in ln.client.display_name.lower() or needle in ln.client.code.lower()
                 or needle in (ln.client.email or "").lower()]
    if nuovi == "1" and ins.prev:
        shown = [ln for ln in shown if ln.is_new]
    return render(request, "distribuzioni/detail.html", user, d=d, lines=lines, f=figures, ins=ins, bq=bq, nuovi=nuovi,
                  benef=Page(request, shown, param="p", per=50, anchor="beneficiari"),
                  net=dist_view.network(ins.lines), strip=dist_view.share_strip(ins.lines),
                  hist=dist_view.histogram(ins.lines), life=dist_view.history(db, d), next_period=nxt.strftime("%Y-%m"),
                  profit_txt=f"{d.profit_cents / 100:.2f}".replace(".", ","),
                  can_cancel=bool(latest and latest.id == d.id))


@router.post("/{dist_id}/modifica")
def edit(dist_id: int, request: Request, profit: str = Form(""), note: str = Form(""),
         user: User = Depends(admin_user), db: Session = Depends(get_db)):
    d = _get(db, dist_id)
    try:
        svc.update_draft(db, d, profit_cents=parse_euro(profit), note=note.strip(), user_id=user.id)
        db.commit()
        flash(request, "Bozza aggiornata")
    except (svc.DistributionError, MoneyError) as exc:
        db.rollback()
        flash(request, str(exc), "err")
    return redirect(f"/distribuzioni/{d.id}")


@router.post("/{dist_id}/conferma")
def confirm(dist_id: int, request: Request, check: str = Form(""), user: User = Depends(admin_user),
            db: Session = Depends(get_db)):
    d = _get(db, dist_id)
    if check.strip().upper() != "CONFERMO":
        flash(request, "Per confermare scrivi CONFERMO nella casella", "err")
        return redirect(f"/distribuzioni/{d.id}")
    try:
        d = svc.confirm(db, dist_id, user_id=user.id)
        db.commit()
        flash(request, f"{period_label(d.period)} confermato: accreditati {format_euro(d.distributed_cents)} "
                       f"a {len(d.lines)} clienti")
    except svc.DistributionError as exc:
        db.rollback()
        flash(request, str(exc), "err")
    return redirect(f"/distribuzioni/{dist_id}")


@router.post("/{dist_id}/annulla")
def cancel(dist_id: int, request: Request, reason: str = Form(""), user: User = Depends(admin_user),
           db: Session = Depends(get_db)):
    try:
        svc.cancel(db, dist_id, reason=reason, user_id=user.id)
        db.commit()
        flash(request, "Distribuzione annullata: gli accrediti sono stati stornati")
    except svc.DistributionError as exc:
        db.rollback()
        flash(request, str(exc), "err")
    return redirect(f"/distribuzioni/{dist_id}")


@router.post("/{dist_id}/elimina")
def delete(dist_id: int, request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    d = _get(db, dist_id)
    try:
        svc.delete_draft(db, d, user_id=user.id)
        db.commit()
        flash(request, "Bozza eliminata")
        return redirect("/distribuzioni")
    except svc.DistributionError as exc:
        db.rollback()
        flash(request, str(exc), "err")
        return redirect(f"/distribuzioni/{dist_id}")


@router.get("/{dist_id}/export.xlsx")
def export_xlsx(dist_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.services import core, dist_view, export
    from app.services.export import Col
    d = _get(db, dist_id)
    if d.status == "BOZZA":
        alloc = svc.preview(db, d)
        holdings = core.all_holdings(db)
        cl = {c.id: c for c in db.scalars(select(Client).where(Client.id.in_(list(alloc.amounts) or [0])))}
        raw = [(cl[cid], holdings[cid], amt) for cid, amt in alloc.amounts.items()]
        units, uv, dist_c = alloc.total_units, alloc.unit_value, alloc.distributed_cents
    else:
        raw = [(ln.client, ln.units, ln.amount_cents) for ln in d.lines]
        units, uv, dist_c = d.total_units, d.unit_value, d.distributed_cents
    ins = dist_view.insights(db, d, raw, units)
    info = [("Mese", period_label(d.period)), ("Stato", d.status.lower()), ("Utile", (d.profit_cents, "euro")),
            ("IBRU totali", units), ("Valore 1 IBRU", (uv, "unit")), ("Distribuito", (dist_c, "euro")),
            ("Beneficiari", ins.beneficiaries)]
    cols = [Col("#", "int"), Col("Codice"), Col("Cliente"), Col("Codice fiscale"), Col("IBAN", width=32),
            Col("IBRU", "int"), Col("% revenue", "pct"), Col("Importo", "euro"), Col("Mese prima", "euro"),
            Col("Differenza", "euro"), Col("Wallet oggi", "euro"), Col("Nuovo")]
    rows = [[ln.rank, ln.client.code, ln.client.display_name, ln.client.tax_code, ln.client.iban, ln.units,
             ln.share_pct, ln.amount_cents, ln.prev_cents, ln.delta_cents, ln.balance_cents,
             "sì" if ln.is_new and ins.prev else ""] for ln in ins.lines]
    return export.response(f"ibru-distribuzione-{d.period:%Y-%m}.xlsx", [("Beneficiari", cols, rows)], info)


@router.get("/{dist_id}/export.csv")
def export(dist_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = _get(db, dist_id)
    if d.status == "BOZZA":
        raise HTTPException(400, "Conferma la distribuzione prima di esportarla")
    buf = io.StringIO()
    w = SafeCsv(buf, delimiter=";")
    w.writerow(["periodo", period_label(d.period)])
    w.writerow(["utile", f"{d.profit_cents / 100:.2f}".replace(".", ",")])
    w.writerow(["riporto mese precedente", f"{d.carry_in_cents / 100:.2f}".replace(".", ",")])
    w.writerow(["ibru totali", d.total_units])
    w.writerow(["valore per ibru", f"{d.unit_value}".replace(".", ",")])
    w.writerow([])
    w.writerow(["codice", "cliente", "codice_fiscale", "iban", "ibru", "importo"])
    for ln in sorted(d.lines, key=lambda x: x.client.code):
        w.writerow([ln.client.code, ln.client.display_name, ln.client.tax_code, ln.client.iban, ln.units,
                    f"{ln.amount_cents / 100:.2f}".replace(".", ",")])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="ibru-distribuzione-{d.period:%Y-%m}.csv"'})
