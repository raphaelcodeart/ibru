"""Settings, audit log and the read-side queries shared by the pages."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Client, LedgerEntry, Payout, Setting, UnitAssignment

DEFAULT_SETTINGS = {
    "unit_nominal_cents": "50000",       # 500 € per IBRU
    "min_payout_cents": "1000",          # pay only balances of at least 10 €
    "company_name": "",
    "company_iban": "",
    "company_bic": "",
    "payment_reason": "Distribuzione utili IBRU",
}


def get_setting(db: Session, key: str) -> str:
    row = db.get(Setting, key)
    return row.value if row else DEFAULT_SETTINGS.get(key, "")


def get_int_setting(db: Session, key: str) -> int:
    try:
        return int(get_setting(db, key))
    except ValueError:
        return int(DEFAULT_SETTINGS[key])


def set_setting(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row:
        row.value = value
    else:
        db.add(Setting(key=key, value=value))


def audit(db: Session, user_id: int | None, action: str, entity: str = "", entity_id: object = "",
          ip: str = "", **detail) -> None:
    db.add(AuditLog(user_id=user_id, action=action, entity=entity, entity_id=str(entity_id or ""),
                    detail=detail, ip=ip))


# --- holdings and balances ---------------------------------------------------

def holdings_query():
    return (select(UnitAssignment.client_id, func.sum(UnitAssignment.units))
            .group_by(UnitAssignment.client_id))


def all_holdings(db: Session, *, active_only: bool = True) -> dict[int, int]:
    q = holdings_query().join(Client, Client.id == UnitAssignment.client_id)
    if active_only:
        q = q.where(Client.active.is_(True))
    return {cid: int(units) for cid, units in db.execute(q)}


def client_units(db: Session, client_id: int) -> int:
    v = db.scalar(select(func.coalesce(func.sum(UnitAssignment.units), 0)).where(UnitAssignment.client_id == client_id))
    return int(v or 0)


def all_balances(db: Session) -> dict[int, int]:
    q = select(LedgerEntry.client_id, func.sum(LedgerEntry.amount_cents)).group_by(LedgerEntry.client_id)
    return {cid: int(v) for cid, v in db.execute(q)}


def client_balance(db: Session, client_id: int) -> int:
    v = db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount_cents), 0)).where(LedgerEntry.client_id == client_id))
    return int(v or 0)


def credited_totals(db: Session) -> dict[int, int]:
    """Net amount received from distributions (credits minus their reversals)."""
    q = (select(LedgerEntry.client_id, func.sum(LedgerEntry.amount_cents))
         .where(LedgerEntry.distribution_id.is_not(None))
         .group_by(LedgerEntry.client_id))
    return {cid: int(v) for cid, v in db.execute(q)}


def paid_totals(db: Session) -> dict[int, int]:
    q = (select(Payout.client_id, func.sum(Payout.amount_cents))
         .where(Payout.status == "ESEGUITO").group_by(Payout.client_id))
    return {cid: int(v) for cid, v in db.execute(q)}


def next_client_code(db: Session) -> str:
    last = db.scalar(select(func.max(Client.id))) or 0
    n = last + 1
    while db.scalar(select(Client.id).where(Client.code == f"IBR-{n:05d}")):
        n += 1
    return f"IBR-{n:05d}"
