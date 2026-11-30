"""Payments to clients and the SEPA credit-transfer file for the bank."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from xml.etree import ElementTree as ET

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Client, LedgerEntry, Payout
from app.services import core
from app.services.calc import format_euro, iban_is_valid, normalize_iban


class PayoutError(ValueError):
    pass


def register(db: Session, client: Client, *, amount_cents: int, paid_on: date, method: str, reference: str,
             note: str, user_id: int, ip: str = "") -> Payout:
    if amount_cents <= 0:
        raise PayoutError("L'importo deve essere maggiore di zero")
    today = date.today()
    if not (date(today.year - 5, 1, 1) <= paid_on <= today + timedelta(days=60)):
        raise PayoutError("Data del pagamento non plausibile")
    reference, note = (reference or "").strip()[:140], (note or "").strip()[:1000]
    # Lock the client row so two concurrent payments cannot both pass the check.
    db.execute(select(Client.id).where(Client.id == client.id).with_for_update())
    balance = core.client_balance(db, client.id)
    if amount_cents > balance:
        raise PayoutError(f"Importo superiore al saldo disponibile ({format_euro(balance)})")
    payout = Payout(client_id=client.id, amount_cents=amount_cents, paid_on=paid_on, method=method,
                    reference=reference.strip(), iban=normalize_iban(client.iban), note=note, created_by=user_id)
    db.add(payout)
    db.flush()
    db.add(LedgerEntry(client_id=client.id, kind="PAGAMENTO", amount_cents=-amount_cents, payout_id=payout.id,
                       description=f"Pagamento {method.lower()} del {paid_on:%d/%m/%Y}"
                                   + (f" · rif. {payout.reference}" if payout.reference else ""),
                       created_by=user_id))
    core.audit(db, user_id, "pagamento.registra", "payout", payout.id, ip=ip, cliente=client.code,
               importo=amount_cents, rif=payout.reference)
    return payout


def cancel(db: Session, payout: Payout, *, reason: str, user_id: int, ip: str = "") -> None:
    # Re-read under lock: a double click must not give the money back twice.
    db.refresh(payout, with_for_update=True)
    if payout.status != "ESEGUITO":
        raise PayoutError("Pagamento già annullato")
    reason = (reason or "").strip()[:1000]
    if not reason:
        raise PayoutError("Indica il motivo")
    payout.status = "ANNULLATO"
    payout.cancelled_at = utcnow()
    payout.cancel_reason = reason
    db.add(LedgerEntry(client_id=payout.client_id, kind="STORNO", amount_cents=payout.amount_cents,
                       payout_id=payout.id, description=f"Storno pagamento del {payout.paid_on:%d/%m/%Y}: {reason}",
                       created_by=user_id))
    core.audit(db, user_id, "pagamento.annulla", "payout", payout.id, ip=ip, motivo=reason)


@dataclass
class Due:
    client: Client
    balance_cents: int
    iban_ok: bool
    iban_changed_at: datetime | None = None   # changed by the client in the last IBAN_WATCH_DAYS


IBAN_WATCH_DAYS = 14


def recent_iban_changes(db: Session) -> dict[int, datetime]:
    """Clients who changed their own IBAN recently: worth a phone call before
    sending money there (a stolen password would show up exactly like this)."""
    from app.models import AuditLog
    since = utcnow() - timedelta(days=IBAN_WATCH_DAYS)
    out: dict[int, datetime] = {}
    for eid, at in db.execute(select(AuditLog.entity_id, AuditLog.created_at)
                              .where(AuditLog.action == "cliente.iban_cambiato", AuditLog.created_at >= since)):
        if str(eid).isdigit():
            out[int(eid)] = max(at, out.get(int(eid), at))
    return out


def due_list(db: Session) -> list[Due]:
    """Clients whose balance reaches the minimum payout threshold."""
    threshold = core.get_int_setting(db, "min_payout_cents")
    balances = core.all_balances(db)
    ids = [cid for cid, bal in balances.items() if bal >= max(threshold, 1)]
    if not ids:
        return []
    clients = db.scalars(select(Client).where(Client.id.in_(ids))).all()
    changed = recent_iban_changes(db)
    out = [Due(c, balances[c.id], iban_is_valid(c.iban), changed.get(c.id)) for c in clients]
    out.sort(key=lambda d: d.client.display_name.lower())
    return out


def sepa_xml(db: Session, items: list[Due], execution_date: date) -> bytes:
    """SEPA Credit Transfer, pain.001.001.03 (accepted by Italian banks' CBI/home banking)."""
    debtor_name = core.get_setting(db, "company_name").strip()
    debtor_iban = normalize_iban(core.get_setting(db, "company_iban"))
    debtor_bic = core.get_setting(db, "company_bic").strip().upper()
    reason = core.get_setting(db, "payment_reason").strip() or "Distribuzione utili IBRU"
    if not debtor_name or not iban_is_valid(debtor_iban):
        raise PayoutError("Imposta ragione sociale e IBAN dell'azienda in Impostazioni prima di generare il file SEPA")
    payable = [d for d in items if d.iban_ok]
    if not payable:
        raise PayoutError("Nessun cliente con IBAN valido da pagare")

    ns = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"
    ET.register_namespace("", ns)

    def el(parent, tag, text=None):
        e = ET.SubElement(parent, f"{{{ns}}}{tag}")
        if text is not None:
            e.text = str(text)
        return e

    def amt(cents: int) -> str:
        return f"{cents // 100}.{cents % 100:02d}"

    msg_id = f"IBRU-{datetime.now():%Y%m%d%H%M%S}"
    total = sum(d.balance_cents for d in payable)
    root = ET.Element(f"{{{ns}}}Document")
    cst = el(root, "CstmrCdtTrfInitn")
    grp = el(cst, "GrpHdr")
    el(grp, "MsgId", msg_id)
    el(grp, "CreDtTm", datetime.now().replace(microsecond=0).isoformat())
    el(grp, "NbOfTxs", len(payable))
    el(grp, "CtrlSum", amt(total))
    el(el(grp, "InitgPty"), "Nm", debtor_name[:70])
    pmt = el(cst, "PmtInf")
    el(pmt, "PmtInfId", msg_id)
    el(pmt, "PmtMtd", "TRF")
    el(pmt, "NbOfTxs", len(payable))
    el(pmt, "CtrlSum", amt(total))
    el(el(el(pmt, "PmtTpInf"), "SvcLvl"), "Cd", "SEPA")
    el(pmt, "ReqdExctnDt", execution_date.isoformat())
    el(el(pmt, "Dbtr"), "Nm", debtor_name[:70])
    el(el(el(pmt, "DbtrAcct"), "Id"), "IBAN", debtor_iban)
    agt = el(el(pmt, "DbtrAgt"), "FinInstnId")
    if debtor_bic:
        el(agt, "BIC", debtor_bic)
    else:
        el(el(agt, "Othr"), "Id", "NOTPROVIDED")
    el(pmt, "ChrgBr", "SLEV")
    for d in payable:
        tx = el(pmt, "CdtTrfTxInf")
        el(el(tx, "PmtId"), "EndToEndId", f"{d.client.code}-{uuid.uuid4().hex[:8]}")
        a = el(el(tx, "Amt"), "InstdAmt", amt(d.balance_cents))
        a.set("Ccy", "EUR")
        el(el(tx, "Cdtr"), "Nm", d.client.display_name[:70])
        el(el(el(tx, "CdtrAcct"), "Id"), "IBAN", normalize_iban(d.client.iban))
        el(el(tx, "RmtInf"), "Ustrd", f"{reason} {d.client.code}"[:140])
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")
