import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.models import AuditLog, Client, DistributionLine, Distribution, LedgerEntry, Payout, UnitAssignment, User
from app.services import clients as svc
from app.services import core, payouts, wallet
from app.services.calc import MoneyError, format_euro, parse_euro, units_from_loss
from app.web import Page, admin_user, client_ip, current_user, flash, redirect, render, SafeCsv

router = APIRouter(prefix="/clienti")
PAGE = 50


def _get(db: Session, client_id: int) -> Client:
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Cliente non trovato")
    return c


@router.get("")
def list_clients(request: Request, q: str = "", page: str = "1", stato: str = "", vista: str = "",
                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = svc.search(db, q)
    if stato == "da_assegnare":
        pending_ids = svc.pending_query().with_only_columns(Client.id)
        stmt = stmt.where(Client.id.in_(pending_ids))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    pages = max(1, -(-total // PAGE))
    page = min(max(1, int(page) if page.isdigit() and len(page) < 9 else 1), pages)
    rows = db.scalars(stmt.offset((page - 1) * PAGE).limit(PAGE)).all()
    holdings = core.all_holdings(db, active_only=False)
    balances = core.all_balances(db)
    credited = core.credited_totals(db)
    pending = db.scalar(select(func.count()).select_from(svc.pending_query().subquery())) or 0
    paid = core.paid_totals(db)
    nd = dict(db.execute(select(DistributionLine.client_id, func.count())
                         .join(Distribution, Distribution.id == DistributionLine.distribution_id)
                         .where(Distribution.status == "CONFERMATA", DistributionLine.amount_cents > 0)
                         .group_by(DistributionLine.client_id)).all())
    units_total = sum(u for u in core.all_holdings(db).values() if u > 0)
    if vista in ("righe", "tabella"):
        request.session["vista_clienti"] = vista
    vista = request.session.get("vista_clienti", "righe")
    if vista not in ("righe", "tabella"):
        vista = "righe"
    return render(request, "clienti/list.html", user, rows=rows, q=q, page=page, pages=pages,
                  total=total, holdings=holdings, balances=balances, credited=credited, stato=stato,
                  pending=pending, paid=paid, nd=nd, units_total=units_total, vista=vista)


@router.get("/export.csv")
def export_clients(user: User = Depends(current_user), db: Session = Depends(get_db)):
    holdings = core.all_holdings(db, active_only=False)
    balances = core.all_balances(db)
    credited = core.credited_totals(db)
    paid = core.paid_totals(db)
    buf = io.StringIO()
    w = SafeCsv(buf, delimiter=";")
    w.writerow(["codice", "cognome", "nome", "ragione_sociale", "codice_fiscale", "email", "telefono", "iban",
                "riferimento_tentrade", "perdita", "ibru", "accreditato", "pagato", "saldo", "attivo"])
    for c in db.scalars(select(Client).order_by(Client.code)):
        w.writerow([c.code, c.last_name, c.first_name, c.company_name, c.tax_code, c.email, c.phone, c.iban,
                    c.tentrade_ref, _plain(c.loss_cents), holdings.get(c.id, 0), _plain(credited.get(c.id, 0)),
                    _plain(paid.get(c.id, 0)), _plain(balances.get(c.id, 0)), "sì" if c.active else "no"])
    return _csv_response(buf.getvalue(), f"ibru-clienti-{date.today():%Y%m%d}.csv")


def _plain(cents: int) -> str:
    return f"{cents / 100:.2f}".replace(".", ",")


def _csv_response(text: str, filename: str) -> Response:
    return Response("﻿" + text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _form_input(form) -> svc.ClientInput:
    data = svc.ClientInput(**{f: form.get(f, "") for f in svc.FIELDS})
    try:
        data.loss_cents = parse_euro(form.get("loss", "") or "0")
    except MoneyError as exc:
        data.errors.append(str(exc))
    return data


@router.get("/nuovo")
def new_form(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    return render(request, "clienti/form.html", user, client=None, form={},
                  nominal=core.get_int_setting(db, "unit_nominal_cents"))


@router.post("/nuovo")
async def create(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    form = await request.form()
    data = _form_input(form)
    try:
        if data.errors:
            raise svc.ClientError("; ".join(data.errors))
        client = svc.create(db, data, grant_units=form.get("grant") == "1", user_id=user.id, ip=client_ip(request))
        db.commit()
    except svc.ClientError as exc:
        db.rollback()
        return render(request, "clienti/form.html", user, client=None, form=form, error=str(exc),
                      nominal=core.get_int_setting(db, "unit_nominal_cents"))
    flash(request, f"Cliente {client.code} creato con {core.client_units(db, client.id)} IBRU")
    return redirect(f"/clienti/{client.id}")


@router.get("/importa")
def import_form(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    return render(request, "clienti/import.html", user, rows=None, nominal=core.get_int_setting(db, "unit_nominal_cents"))


@router.get("/modello.csv")
def import_template(user: User = Depends(current_user)):
    return _csv_response(svc.TEMPLATE_CSV, "ibru-modello-import.csv")


@router.post("/importa")
async def import_preview(request: Request, file: UploadFile | None = File(None), content: str = Form(""),
                         confirm: str = Form(""), user: User = Depends(admin_user), db: Session = Depends(get_db)):
    if file is not None and file.filename:
        raw = await file.read()
        if len(raw) > 5_000_000:
            flash(request, "File troppo grande (max 5 MB)", "err")
            return redirect("/clienti/importa")
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            content = raw.decode("latin-1")
    rows, problems = svc.parse_csv(db, content)
    nominal = core.get_int_setting(db, "unit_nominal_cents")
    if confirm == "1" and not problems:
        created = svc.import_rows(db, rows, user_id=user.id, ip=client_ip(request))
        db.commit()
        flash(request, f"Importati {created} clienti")
        return redirect("/clienti")
    summary = {
        "ok": sum(1 for r in rows if r.status == "ok"),
        "skip": sum(1 for r in rows if r.status != "ok"),
        "units": sum(r.units for r in rows if r.status == "ok"),
        "loss": sum(r.data.loss_cents for r in rows if r.status == "ok"),
    }
    return render(request, "clienti/import.html", user, rows=rows, problems=problems, content=content,
                  summary=summary, nominal=nominal)


@router.get("/export.xlsx")
def export_clients_xlsx(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.services import export
    from app.services.export import Col
    holdings = core.all_holdings(db, active_only=False)
    balances, credited, paid = core.all_balances(db), core.credited_totals(db), core.paid_totals(db)
    total = sum(u for u in core.all_holdings(db).values() if u > 0) or 1
    rows = [[c.code, c.last_name, c.first_name, c.company_name, c.email, c.phone, c.tax_code, c.iban,
             holdings.get(c.id, 0), holdings.get(c.id, 0) * 100 / total if c.active else 0, credited.get(c.id, 0),
             paid.get(c.id, 0), balances.get(c.id, 0), "attivo" if c.active else "sospeso",
             "sì" if c.can_login else "", c.registered_at or c.created_at]
            for c in db.scalars(select(Client).order_by(Client.code))]
    cols = [Col("Codice"), Col("Cognome"), Col("Nome"), Col("Ragione sociale"), Col("Email"), Col("Telefono"),
            Col("Codice fiscale"), Col("IBAN", width=32), Col("IBRU", "int"), Col("% revenue", "pct"),
            Col("Ricevuto", "euro"), Col("Pagato", "euro"), Col("Saldo wallet", "euro"), Col("Stato"),
            Col("Area clienti"), Col("Iscritto il", "datetime")]
    return export.response(f"ibru-clienti-{export.today_tag()}.xlsx", [("Clienti", cols, rows)])


@router.get("/{client_id}/movimenti.xlsx")
def client_tx_xlsx(client_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.routes.tools import tx_xlsx
    c = _get(db, client_id)
    return tx_xlsx(wallet.for_client(db, c).tx, f"ibru-{c.code}-movimenti.xlsx")


@router.get("/{client_id}/movimenti.csv")
def client_tx_csv(client_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.routes.tools import tx_csv
    c = _get(db, client_id)
    return tx_csv(wallet.for_client(db, c).tx, f"ibru-{c.code}-movimenti.csv")


@router.get("/{client_id}")
def detail(client_id: int, request: Request, tipo: str = "", op: str = "", importo: str = "", motivo: str = "",
           user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _get(db, client_id)
    dist_lines = db.execute(select(DistributionLine, Distribution)
                            .join(Distribution, Distribution.id == DistributionLine.distribution_id)
                            .where(DistributionLine.client_id == c.id, Distribution.status == "CONFERMATA")
                            .order_by(Distribution.period.desc())).all()
    w = wallet.for_client(db, c)
    iban_change = db.scalar(select(AuditLog).where(AuditLog.action == "cliente.iban_cambiato", AuditLog.entity == "client",
                                                   AuditLog.entity_id == str(c.id)).order_by(AuditLog.id.desc()).limit(1))
    txs = w.tx
    if tipo == "denaro":
        txs = [t for t in txs if t.amount_cents is not None]
    elif tipo == "ibru":
        txs = [t for t in txs if t.units is not None]
    units = core.client_units(db, c.id)
    ledger = db.scalars(select(LedgerEntry).where(LedgerEntry.client_id == c.id).order_by(LedgerEntry.id.desc())).all()
    pays = db.scalars(select(Payout).where(Payout.client_id == c.id).order_by(Payout.id.desc())).all()
    balance = sum(e.amount_cents for e in ledger)
    credited = sum(e.amount_cents for e in ledger if e.distribution_id)
    nominal = core.get_int_setting(db, "unit_nominal_cents")
    return render(request, "clienti/detail.html", user, c=c, units=units, ledger=ledger, pays=pays, balance=balance,
                  credited=credited, nominal=nominal, today=date.today(), w=w, tipo=tipo,
                  txs=Page(request, txs, param="pt", per=25, anchor="transazioni"),
                  dist_lines=Page(request, dist_lines, param="pd", per=12, anchor="distribuzioni"),
                  pays_p=Page(request, pays, param="pp", per=10, anchor="pagamenti"),
                  assign_p=Page(request, list(reversed(c.assignments)), param="pi", per=8, anchor="ibru"),
                  ops=wallet.OPS, iban_change=iban_change,
                  pre={"op": op if op in wallet.OPS else "", "importo": importo, "motivo": motivo},
                  expected_units=units_from_loss(c.loss_cents, nominal)[0])


@router.get("/{client_id}/modifica")
def edit_form(client_id: int, request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    c = _get(db, client_id)
    form = {f: getattr(c, f) for f in svc.FIELDS} | {"loss": format_euro(c.loss_cents).replace(" €", "")}
    return render(request, "clienti/form.html", user, client=c, form=form,
                  nominal=core.get_int_setting(db, "unit_nominal_cents"))


@router.post("/{client_id}/modifica")
async def edit(client_id: int, request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    c = _get(db, client_id)
    form = await request.form()
    data = _form_input(form)
    try:
        if data.errors:
            raise svc.ClientError("; ".join(data.errors))
        svc.update(db, c, data, user_id=user.id, ip=client_ip(request))
        db.commit()
    except svc.ClientError as exc:
        db.rollback()
        return render(request, "clienti/form.html", user, client=c, form=form, error=str(exc),
                      nominal=core.get_int_setting(db, "unit_nominal_cents"))
    flash(request, "Dati aggiornati. Le IBRU non cambiano da sole: usa «Rettifica IBRU» se serve.")
    return redirect(f"/clienti/{c.id}")


@router.post("/{client_id}/ibru")
def adjust(client_id: int, request: Request, units: str = Form("0"), reason: str = Form(""),
           user: User = Depends(admin_user), db: Session = Depends(get_db)):
    c = _get(db, client_id)
    try:
        raw = units.strip()
        units = int(raw) if raw.lstrip("+-").isdigit() and len(raw) < 12 else 0
        svc.adjust_units(db, c, units=units, reason=reason, user_id=user.id, ip=client_ip(request))
        db.commit()
        flash(request, f"IBRU {'aggiunte' if units > 0 else 'tolte'}: {abs(units)}")
    except svc.ClientError as exc:
        db.rollback()
        flash(request, str(exc), "err")
    return redirect(f"/clienti/{c.id}")


@router.post("/{client_id}/password")
def set_client_password(client_id: int, request: Request, new: str = Form(""), user: User = Depends(admin_user),
                        db: Session = Depends(get_db)):
    """Old email + password access: only with CLIENT_PASSWORD_LOGIN on."""
    from app.routes.auth import hasher
    from app.web import password_login_on
    c = _get(db, client_id)
    if not password_login_on():
        flash(request, "L'accesso con email e password è spento: i clienti entrano con Mamify", "err")
    elif len(new) < svc.MIN_PASSWORD or len(new) > 256:
        flash(request, f"La password deve avere tra {svc.MIN_PASSWORD} e 256 caratteri", "err")
    else:
        c.password_hash = hasher.hash(new)
        c.registered_at = c.registered_at or utcnow()
        c.failed_logins, c.locked_until = 0, None   # the admin's reset also unlocks the account
        core.audit(db, user.id, "cliente.password_reimpostata", "client", c.id, ip=client_ip(request))
        db.commit()
        flash(request, "Nuova password impostata: comunicala al cliente")
    return redirect(f"/clienti/{c.id}")


@router.post("/{client_id}/stato")
def toggle_active(client_id: int, request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    c = _get(db, client_id)
    c.active = not c.active
    core.audit(db, user.id, "cliente.attiva" if c.active else "cliente.sospendi", "client", c.id, ip=client_ip(request))
    db.commit()
    flash(request, "Cliente riattivato" if c.active else
          "Cliente sospeso: non partecipa alle prossime distribuzioni (saldo e storico restano)")
    return redirect(f"/clienti/{c.id}")


@router.post("/{client_id}/pagamento")
def pay(client_id: int, request: Request, amount: str = Form(""), paid_on: date = Form(...), method: str = Form("BONIFICO"),
        reference: str = Form(""), note: str = Form(""), user: User = Depends(admin_user), db: Session = Depends(get_db)):
    c = _get(db, client_id)
    try:
        payouts.register(db, c, amount_cents=parse_euro(amount), paid_on=paid_on,
                         method="ALTRO" if method == "ALTRO" else "BONIFICO", reference=reference, note=note,
                         user_id=user.id, ip=client_ip(request))
        db.commit()
        flash(request, "Pagamento registrato")
    except (payouts.PayoutError, MoneyError) as exc:
        db.rollback()
        flash(request, str(exc), "err")
    return redirect(f"/clienti/{c.id}")


@router.get("/{client_id}/estratto")
def statement(client_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _get(db, client_id)
    lines = db.execute(
        select(DistributionLine, Distribution)
        .join(Distribution, Distribution.id == DistributionLine.distribution_id)
        .where(DistributionLine.client_id == c.id, Distribution.status == "CONFERMATA")
        .order_by(Distribution.period)).all()
    ledger = db.scalars(select(LedgerEntry).where(LedgerEntry.client_id == c.id).order_by(LedgerEntry.id)).all()
    assignments = db.scalars(select(UnitAssignment).where(UnitAssignment.client_id == c.id)
                             .order_by(UnitAssignment.id)).all()
    running, rows = 0, []
    for e in ledger:
        running += e.amount_cents
        rows.append((e, running))
    return render(request, "clienti/statement.html", user, c=c, lines=lines, rows=rows, assignments=assignments,
                  units=core.client_units(db, c.id), company=core.get_setting(db, "company_name"), today=date.today())
