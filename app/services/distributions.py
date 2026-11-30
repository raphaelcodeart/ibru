"""Monthly distributions: draft -> confirmed (credits written) -> optionally cancelled.

Rules:
- one live distribution per month;
- months are confirmed in order: a draft can be confirmed only if no later
  month is already confirmed, so the rounding rest carried from month to
  month is always well defined;
- only the most recent confirmed distribution can be cancelled; cancelling
  writes STORNO entries, never deletes credits.
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Distribution, DistributionLine, LedgerEntry
from app.services import core
from app.services.calc import Allocation, allocate, format_euro, period_label


class DistributionError(ValueError):
    pass


def last_confirmed(db: Session, before: date | None = None) -> Distribution | None:
    q = select(Distribution).where(Distribution.status == "CONFERMATA")
    if before is not None:
        q = q.where(Distribution.period < before)
    return db.scalar(q.order_by(Distribution.period.desc()).limit(1))


def carry_in_for(db: Session, period: date) -> int:
    prev = last_confirmed(db, before=period)
    return prev.residual_cents if prev else 0


def preview(db: Session, dist: Distribution) -> Allocation:
    """Live computation for a draft (current holdings of active clients)."""
    carry = carry_in_for(db, dist.period)
    return allocate(dist.profit_cents + carry, core.all_holdings(db))


def _fill_from(dist: Distribution, alloc: Allocation, carry: int) -> None:
    dist.carry_in_cents = carry
    dist.distributable_cents = alloc.distributable_cents
    dist.total_units = alloc.total_units
    dist.unit_value = alloc.unit_value
    dist.distributed_cents = alloc.distributed_cents
    dist.residual_cents = alloc.residual_cents


def create_draft(db: Session, *, period: date, profit_cents: int, note: str, user_id: int) -> Distribution:
    note = (note or "")[:2000]
    if profit_cents <= 0:
        raise DistributionError("L'utile deve essere maggiore di zero")
    exists = db.scalar(select(Distribution).where(Distribution.period == period, Distribution.status != "ANNULLATA"))
    if exists:
        raise DistributionError(f"Esiste già una distribuzione per {period_label(period)}")
    later = db.scalar(select(Distribution).where(Distribution.status == "CONFERMATA", Distribution.period > period))
    if later:
        raise DistributionError(f"{period_label(later.period)} è già confermato: non si può inserire un mese precedente")
    dist = Distribution(period=period, profit_cents=profit_cents, note=note, created_by=user_id)
    db.add(dist)
    db.flush()
    carry = carry_in_for(db, period)
    _fill_from(dist, allocate(profit_cents + carry, core.all_holdings(db)), carry)
    core.audit(db, user_id, "distribuzione.bozza", "distribution", dist.id,
               periodo=period.isoformat(), utile=profit_cents)
    return dist


def update_draft(db: Session, dist: Distribution, *, profit_cents: int, note: str, user_id: int) -> None:
    db.refresh(dist, with_for_update=True)   # not while someone is confirming it
    note = (note or "")[:2000]
    if dist.status != "BOZZA":
        raise DistributionError("Solo una bozza si può modificare")
    if profit_cents <= 0:
        raise DistributionError("L'utile deve essere maggiore di zero")
    dist.profit_cents = profit_cents
    dist.note = note
    core.audit(db, user_id, "distribuzione.modifica", "distribution", dist.id, utile=profit_cents)


def delete_draft(db: Session, dist: Distribution, *, user_id: int) -> None:
    db.refresh(dist, with_for_update=True)
    if dist.status != "BOZZA":
        raise DistributionError("Solo una bozza si può eliminare")
    core.audit(db, user_id, "distribuzione.elimina_bozza", "distribution", dist.id, periodo=dist.period.isoformat())
    db.delete(dist)


def confirm(db: Session, dist_id: int, *, user_id: int) -> Distribution:
    dist = db.scalar(select(Distribution).where(Distribution.id == dist_id).with_for_update())
    if dist is None:
        raise DistributionError("Distribuzione non trovata")
    if dist.status != "BOZZA":
        raise DistributionError("Questa distribuzione è già stata confermata o annullata")
    later = db.scalar(select(Distribution).where(Distribution.status == "CONFERMATA", Distribution.period > dist.period))
    if later:
        raise DistributionError(f"{period_label(later.period)} è già confermato: conferma i mesi in ordine")
    carry = carry_in_for(db, dist.period)
    holdings = core.all_holdings(db)  # snapshot: the same numbers decide and get stored
    alloc = allocate(dist.profit_cents + carry, holdings)
    if alloc.total_units == 0:
        raise DistributionError("Nessuna IBRU assegnata: non c'è nessuno a cui distribuire")
    _fill_from(dist, alloc, carry)
    label = period_label(dist.period)
    for cid, cents in alloc.amounts.items():
        db.add(DistributionLine(distribution_id=dist.id, client_id=cid, units=holdings[cid], amount_cents=cents))
        if cents > 0:
            db.add(LedgerEntry(client_id=cid, kind="ACCREDITO", amount_cents=cents, distribution_id=dist.id,
                               description=f"Distribuzione utili {label} · {holdings[cid]} IBRU",
                               created_by=user_id))
    dist.status = "CONFERMATA"
    dist.confirmed_at = utcnow()
    dist.confirmed_by = user_id
    core.audit(db, user_id, "distribuzione.conferma", "distribution", dist.id, periodo=dist.period.isoformat(),
               distribuito=alloc.distributed_cents, ibru=alloc.total_units, riporto=alloc.residual_cents)
    return dist


def cancel(db: Session, dist_id: int, *, reason: str, user_id: int) -> Distribution:
    dist = db.scalar(select(Distribution).where(Distribution.id == dist_id).with_for_update())
    if dist is None or dist.status != "CONFERMATA":
        raise DistributionError("Si può annullare solo una distribuzione confermata")
    latest = last_confirmed(db)
    if latest is None or latest.id != dist.id:
        raise DistributionError("Si può annullare solo l'ultima distribuzione confermata")
    if not reason.strip():
        raise DistributionError("Indica il motivo dell'annullamento")
    reason = reason.strip()[:1000]
    label = period_label(dist.period)
    for line in dist.lines:
        if line.amount_cents > 0:
            db.add(LedgerEntry(client_id=line.client_id, kind="STORNO", amount_cents=-line.amount_cents,
                               distribution_id=dist.id, description=f"Storno distribuzione {label}: {reason}",
                               created_by=user_id))
    dist.status = "ANNULLATA"
    dist.cancelled_at = utcnow()
    dist.cancelled_by = user_id
    dist.cancel_reason = reason
    core.audit(db, user_id, "distribuzione.annulla", "distribution", dist.id, motivo=reason,
               stornato=format_euro(dist.distributed_cents))
    return dist
