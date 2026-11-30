"""Admin tools: simulator, all transactions (wallets), statistics."""

import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Client, Distribution, User
from app.services import clients as clients_svc
from app.models import DistributionLine
from app.services import dist_view, distributions, export, simulation, stats, wallet
from app.services.export import Col
from app.services.calc import MoneyError, format_euro, parse_euro
from app.web import TZ, Page, admin_user, client_ip, current_user, flash, redirect, render, safe_back, SafeCsv

router = APIRouter()
PAGE = 50


def _prev_month() -> str:
    t = date.today()
    return date(t.year - (t.month == 1), 12 if t.month == 1 else t.month - 1, 1).strftime("%Y-%m")


def _int_param(value: str) -> int:
    """Lenient integer for optional form fields: empty or invalid -> 0."""
    try:
        n = int(str(value).strip().replace(".", "")[:12] or 0)
        return n if 0 <= n <= 2_000_000_000 else 0
    except ValueError:
        return 0


def _simulate(db: Session, importo: str, valore: str, resto: str, attesa: int):
    error, sim = "", None
    include_carry = resto == "1"
    if valore and not importo:
        # inverse mode: "I want 1 IBRU to be worth X €"
        try:
            v = Decimal(valore.replace(".", "").replace(",", ".").replace("€", "").strip())
            if v <= 0:
                raise InvalidOperation
            importo = f"{simulation.amount_for_unit_value(db, v) / 100:.2f}".replace(".", ",")
            include_carry = False
        except InvalidOperation:
            error = "Valore per IBRU non valido"
    if importo and not error:
        try:
            sim = simulation.run(db, parse_euro(importo), include_carry=include_carry,
                                 pending_units=max(0, min(attesa, 100_000)))
        except (MoneyError, ValueError) as exc:
            error = str(exc)
    return sim, importo, include_carry, error


@router.get("/simulatore")
def simulator(request: Request, importo: str = "", valore: str = "", resto: str = "1", attesa: str = "",
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    attesa = _int_param(attesa)
    sim, importo, include_carry, error = _simulate(db, importo, valore, resto, attesa)
    ctx = {}
    if sim and sim.rows:
        last = distributions.last_confirmed(db)
        prev = {}
        if last:
            prev = dict(db.execute(select(DistributionLine.client_id, DistributionLine.amount_cents)
                                   .where(DistributionLine.distribution_id == last.id)).all())
        lines = [dist_view.Line(client=r.client, units=r.units, amount_cents=r.amount_cents, share_pct=r.share_pct,
                                prev_cents=prev.get(r.client.id) if last else None, balance_cents=r.balance_now)
                 for r in sim.rows]
        for i, ln in enumerate(lines, 1):
            ln.rank = i
        ctx = {"last": last, "net": dist_view.network(lines), "strip": dist_view.share_strip(lines),
               "prev": prev, "vs_last": (sim.distributed_cents - last.distributed_cents) if last else None,
               "uv_delta": float((sim.unit_value - last.unit_value) * 100 / last.unit_value) if last and last.unit_value else None,
               "hypo_ids": {r.client.id for r in sim.rows if r.hypothetical}}
    pending = db.scalar(select(func.count()).select_from(clients_svc.pending_query().subquery())) or 0
    sim_rows = Page(request, sim.rows if sim else [], param="p", per=50, anchor="riparto")
    return render(request, "strumenti/simulatore.html", user, sim=sim, sim_rows=sim_rows, importo=importo, valore=valore,
                  include_carry=include_carry, error=error, total_units=simulation.total_units(db),
                  carry=simulation.current_carry(db), attesa=attesa, pending=pending,
                  presets=[100_000, 500_000, 1_000_000, 2_500_000, 5_000_000], **ctx)


@router.get("/simulatore.xlsx")
def simulator_xlsx(importo: str = "", valore: str = "", resto: str = "1", attesa: str = "",
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    attesa = _int_param(attesa)
    sim, importo, _, error = _simulate(db, importo, valore, resto, attesa)
    if not sim:
        raise HTTPException(400, error or "Inserisci un importo da simulare")
    cols = [Col("Codice"), Col("Cliente"), Col("IBRU", "int"), Col("% revenue", "pct"), Col("Riceverebbe", "euro"),
            Col("Wallet oggi", "euro"), Col("Wallet dopo", "euro"), Col("Ipotetico")]
    rows = [[r.client.code, r.client.display_name, r.units, r.share_pct, r.amount_cents, r.balance_now,
             r.balance_after, "sì" if r.hypothetical else ""] for r in sim.rows]
    info = [("SIMULAZIONE (nulla è stato salvato)", ""), ("Utile", (sim.amount_cents, "euro")),
            ("Resto precedente", (sim.carry_cents, "euro")), ("IBRU totali", sim.total_units),
            ("Valore 1 IBRU", (sim.unit_value, "unit")), ("Distribuito", (sim.distributed_cents, "euro")),
            ("Resto al mese dopo", (sim.residual_cents, "euro"))]
    return export.response(f"ibru-simulazione-{export.today_tag()}.xlsx", [("Simulazione", cols, rows)], info)


def _filtered_tx(db: Session, tipo: str, q: str, dal: str, al: str):
    ids = None
    if q.strip():
        ids = list(db.scalars(clients_svc.search(db, q).with_only_columns(Client.id)))
    txs = wallet.transactions(db, ids)
    clients = {c.id: c for c in db.scalars(select(Client).where(Client.id.in_({t.client for t in txs} or {0})))}
    for t in txs:
        t.client = clients.get(t.client)
    txs.reverse()
    if tipo == "denaro":
        txs = [t for t in txs if t.amount_cents is not None]
    elif tipo == "ibru":
        txs = [t for t in txs if t.units is not None]
    elif tipo in wallet.KINDS:
        txs = [t for t in txs if t.kind == tipo]
    try:
        if dal:
            d0 = date.fromisoformat(dal)
            txs = [t for t in txs if t.at.astimezone(TZ).date() >= d0]
        if al:
            d1 = date.fromisoformat(al)
            txs = [t for t in txs if t.at.astimezone(TZ).date() <= d1]
    except ValueError:
        pass
    return txs


@router.get("/movimenti")
def movements(request: Request, tipo: str = "", q: str = "", dal: str = "", al: str = "",
              op: str = "", cliente: str = "", importo: str = "", motivo: str = "",
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    txs = _filtered_tx(db, tipo, q, dal, al)
    cliente = _int_param(cliente)
    sums = {
        "in": sum(t.amount_cents for t in txs if t.amount_cents and t.amount_cents > 0),
        "out": -sum(t.amount_cents for t in txs if t.amount_cents and t.amount_cents < 0),
        "units": sum(t.units for t in txs if t.units),
        "count": len(txs),
    }
    return render(request, "strumenti/movimenti.html", user, rows=Page(request, txs, per=PAGE), sums=sums,
                  tipo=tipo, q=q, dal=dal, al=al,
                  kinds=wallet.KINDS, totals=wallet.totals(db), ops=wallet.OPS,
                  all_clients=db.scalars(select(Client).order_by(Client.last_name, Client.first_name, Client.company_name)).all(),
                  pre={"op": op if op in wallet.OPS else "", "cliente": db.get(Client, cliente) if cliente else None,
                       "importo": importo, "motivo": motivo}, today=date.today())


def _find_client(db: Session, raw: str) -> Client | None:
    raw = (raw or "").strip()
    if raw.isdigit():
        return db.get(Client, int(raw))
    code = raw.split("·")[0].strip().upper()
    return db.scalar(select(Client).where(Client.code == code))


@router.post("/movimenti/operazione")
def manual_operation(request: Request, cliente: str = Form(""), op: str = Form(""), importo: str = Form(""),
                     motivo: str = Form(""), data: str = Form(""), riferimento: str = Form(""), back: str = Form(""),
                     user: User = Depends(admin_user), db: Session = Depends(get_db)):
    target = safe_back(back, "/movimenti")
    c = _find_client(db, cliente)
    try:
        if not c:
            raise wallet.WalletError("Cliente non trovato: sceglilo dall'elenco")
        paid_on = date.fromisoformat(data[:10]) if data else None
        msg = wallet.manual(db, c, op=op, amount_cents=parse_euro(importo), reason=motivo, user_id=user.id,
                            paid_on=paid_on, reference=riferimento, ip=client_ip(request))
        db.commit()
        flash(request, msg)
    except (wallet.WalletError, MoneyError, ValueError) as exc:
        db.rollback()
        flash(request, str(exc), "err")
    return redirect(target)


@router.get("/movimenti.xlsx")
def movements_xlsx(tipo: str = "", q: str = "", dal: str = "", al: str = "",
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    return tx_xlsx(_filtered_tx(db, tipo, q, dal, al), f"ibru-movimenti-{export.today_tag()}.xlsx")


def tx_xlsx(txs, filename: str):
    cols = [Col("Data", "datetime"), Col("Codice"), Col("Cliente"), Col("Tipo"), Col("Descrizione", width=50),
            Col("Importo", "euro"), Col("Saldo wallet dopo", "euro"), Col("IBRU", "int"), Col("IBRU dopo", "int")]
    rows = [[t.at, t.client.code if t.client else "", t.client.display_name if t.client else "", t.label,
             t.description, t.amount_cents, t.balance_cents if t.amount_cents is not None else None, t.units,
             t.units_after] for t in txs]
    return export.response(filename, [("Movimenti", cols, rows)])


@router.get("/movimenti.csv")
def movements_csv(tipo: str = "", q: str = "", dal: str = "", al: str = "",
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    return tx_csv(_filtered_tx(db, tipo, q, dal, al), f"ibru-movimenti-{date.today():%Y%m%d}.csv")


def tx_csv(txs, filename: str) -> Response:
    buf = io.StringIO()
    w = SafeCsv(buf, delimiter=";")
    w.writerow(["data", "codice", "cliente", "tipo", "descrizione", "importo", "saldo_dopo", "ibru", "ibru_dopo"])
    for t in txs:
        c = t.client
        w.writerow([t.at.astimezone(TZ).strftime("%d/%m/%Y %H:%M"), c.code if c else "", c.display_name if c else "",
                    t.label, t.description,
                    "" if t.amount_cents is None else f"{t.amount_cents / 100:.2f}".replace(".", ","),
                    f"{t.balance_cents / 100:.2f}".replace(".", ","),
                    "" if t.units is None else t.units, t.units_after])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/statistiche.xlsx")
def statistics_xlsx(user: User = Depends(current_user), db: Session = Depends(get_db)):
    o, h = stats.overview(db), stats.holders(db, limit=1000)
    dists = db.scalars(select(Distribution).where(Distribution.status == "CONFERMATA").order_by(Distribution.period)).all()
    summary = [["IBRU in circolazione", o["units"]], ["Titolari", o["holders"]], ["Clienti", o["clients"]],
               ["In attesa di IBRU", o["pending"]], ["Distribuito in totale (€)", o["w_earned"] / 100],
               ["Pagato (€)", o["w_paid"] / 100], ["Da pagare (€)", o["w_owed"] / 100], ["Mesi distribuiti", o["months"]]]
    return export.response(f"ibru-statistiche-{export.today_tag()}.xlsx", [
        ("Riepilogo", [Col("Voce", width=30), Col("Valore", width=18)], summary),
        ("Mesi", [Col("Mese", "date"), Col("Utile", "euro"), Col("IBRU", "int"), Col("Valore 1 IBRU", "unit"),
                  Col("Distribuito", "euro"), Col("Resto", "euro")],
         [[d.period, d.profit_cents, d.total_units, d.unit_value, d.distributed_cents, d.residual_cents] for d in dists]),
        ("Titolari", [Col("Codice"), Col("Cliente"), Col("IBRU", "int"), Col("% revenue", "pct"), Col("Wallet", "euro")],
         [[t["client"].code, t["client"].display_name, t["units"], t["pct"], t["balance"]] for t in h["top"]]),
    ])


@router.get("/statistiche")
def statistics(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return render(request, "strumenti/statistiche.html", user, o=stats.overview(db), sr=stats.series(db),
                  h=stats.holders(db), euro=format_euro)
