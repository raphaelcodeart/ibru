"""The symbolic wallet of a client: every total and every transaction.

Nothing here is stored separately: the wallet is computed from the ledger
(money) and the IBRU movements (units), so it can never drift from them."""

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Client, LedgerEntry, UnitAssignment
from app.services import core
from app.services.calc import format_euro

# Kinds shown in the transaction list: money (ledger) and units (IBRU).
KINDS = {
    "ACCREDITO": "Accredito",
    "PAGAMENTO": "Pagamento",
    "STORNO": "Storno",
    "RETTIFICA": "Rettifica manuale",
    "ASSEGNAZIONE": "IBRU assegnate",
    "RETTIFICA_IBRU": "Rettifica IBRU",
    "REVOCA": "IBRU revocate",
}


@dataclass
class Tx:
    at: datetime
    kind: str                     # one of KINDS
    description: str
    amount_cents: int | None = None   # money movements
    units: int | None = None          # IBRU movements
    balance_cents: int = 0            # wallet balance after this row
    units_after: int = 0              # IBRU held after this row
    client: Client | None = None
    distribution_id: int | None = None
    payout_id: int | None = None

    @property
    def label(self) -> str:
        return KINDS.get(self.kind, self.kind.lower())


@dataclass
class Wallet:
    units: int = 0
    share_pct: float = 0.0            # of all IBRU held by active clients
    credited_cents: int = 0           # distribution credits (gross)
    reversed_cents: int = 0           # credits cancelled (storno of distributions), positive number
    paid_cents: int = 0               # payouts net of cancelled payouts, positive number
    adjust_cents: int = 0             # manual balance corrections
    balance_cents: int = 0            # = credited - reversed - paid + adjust
    last_credit_at: datetime | None = None
    last_payout_at: datetime | None = None
    tx: list[Tx] = field(default_factory=list)   # newest first

    @property
    def earned_cents(self) -> int:
        return self.credited_cents - self.reversed_cents


def _unit_kind(a: UnitAssignment) -> str:
    return "RETTIFICA_IBRU" if a.kind == "RETTIFICA" else a.kind


def transactions(db: Session, client_ids: list[int] | None = None) -> list[Tx]:
    """All movements, oldest first, with running balance and IBRU per client."""
    lq = select(LedgerEntry).order_by(LedgerEntry.created_at, LedgerEntry.id)
    uq = select(UnitAssignment).order_by(UnitAssignment.created_at, UnitAssignment.id)
    if client_ids is not None:
        lq = lq.where(LedgerEntry.client_id.in_(client_ids))
        uq = uq.where(UnitAssignment.client_id.in_(client_ids))
    rows: list[tuple[datetime, int, Tx, int]] = []
    for e in db.scalars(lq):
        rows.append((e.created_at, 1, Tx(at=e.created_at, kind=e.kind, description=e.description,
                                         amount_cents=e.amount_cents, distribution_id=e.distribution_id,
                                         payout_id=e.payout_id), e.client_id))
    for a in db.scalars(uq):
        rows.append((a.created_at, 0, Tx(at=a.created_at, kind=_unit_kind(a), description=a.reason,
                                         units=a.units), a.client_id))
    rows.sort(key=lambda r: (r[0], r[1]))
    balance: dict[int, int] = {}
    units: dict[int, int] = {}
    out = []
    for _, _, tx, cid in rows:
        if tx.amount_cents is not None:
            balance[cid] = balance.get(cid, 0) + tx.amount_cents
        if tx.units is not None:
            units[cid] = units.get(cid, 0) + tx.units
        tx.balance_cents = balance.get(cid, 0)
        tx.units_after = units.get(cid, 0)
        tx.client = cid  # resolved to a Client by the caller when needed
        out.append(tx)
    return out


def for_client(db: Session, client: Client) -> Wallet:
    w = Wallet()
    txs = transactions(db, [client.id])
    for t in txs:
        t.client = client
        if t.amount_cents is None:
            continue
        if t.kind == "ACCREDITO":
            w.credited_cents += t.amount_cents
            w.last_credit_at = t.at
        elif t.kind == "STORNO" and t.distribution_id:
            w.reversed_cents -= t.amount_cents
        elif t.kind == "PAGAMENTO":
            w.paid_cents -= t.amount_cents
            w.last_payout_at = t.at
        elif t.kind == "STORNO" and t.payout_id:
            w.paid_cents -= t.amount_cents       # a cancelled payout gives the money back
        elif t.kind == "RETTIFICA":
            w.adjust_cents += t.amount_cents
    w.balance_cents = sum(t.amount_cents for t in txs if t.amount_cents is not None)
    w.units = core.client_units(db, client.id)
    total = sum(u for u in core.all_holdings(db).values() if u > 0)
    w.share_pct = (w.units * 100 / total) if total and client.active else 0.0
    w.tx = list(reversed(txs))
    return w


def totals(db: Session) -> dict:
    """System-wide wallet totals (all clients)."""
    by_kind = dict(db.execute(select(LedgerEntry.kind, func.coalesce(func.sum(LedgerEntry.amount_cents), 0))
                              .group_by(LedgerEntry.kind)).all())
    storno_dist = db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount_cents), 0))
                            .where(LedgerEntry.kind == "STORNO", LedgerEntry.distribution_id.is_not(None))) or 0
    storno_pay = db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount_cents), 0))
                           .where(LedgerEntry.kind == "STORNO", LedgerEntry.payout_id.is_not(None))) or 0
    credited = int(by_kind.get("ACCREDITO", 0))
    paid = -int(by_kind.get("PAGAMENTO", 0)) - int(storno_pay)
    balances = core.all_balances(db)
    return {
        "credited": credited,
        "reversed": -int(storno_dist),
        "earned": credited + int(storno_dist),
        "paid": paid,
        "adjust": int(by_kind.get("RETTIFICA", 0)),
        "owed": sum(b for b in balances.values() if b > 0),
        "balance": sum(balances.values()),
        "wallets": sum(1 for b in balances.values() if b > 0),
    }


# --- manual operations on one client's wallet -------------------------------

class WalletError(ValueError):
    pass


# Order = order of the buttons; "accredito" is the default choice.
OPS = {
    "accredito": "Accredito sul wallet (aggiunge un importo al cliente)",
    "storno": "Storno (toglie un importo sbagliato)",
    "bonifico": "Pagamento eseguito (bonifico già fatto: scala il wallet)",
}


def manual(db: Session, client: Client, *, op: str, amount_cents: int, reason: str, user_id: int,
           paid_on=None, reference: str = "", ip: str = "") -> str:
    """Admin correction on a single client. Never edits or deletes old rows:
    it adds a new movement, so the history always explains the balance."""
    from app.services import payouts

    reason = (reason or "").strip()[:1000]
    if amount_cents <= 0:
        raise WalletError("L'importo deve essere maggiore di zero")
    if op not in OPS:
        raise WalletError("Operazione non valida")
    if op == "bonifico":
        if paid_on is None:
            raise WalletError("Indica la data del bonifico")
        try:
            payouts.register(db, client, amount_cents=amount_cents, paid_on=paid_on, method="BONIFICO",
                             reference=reference.strip(), note=reason, user_id=user_id, ip=ip)
        except payouts.PayoutError as exc:
            raise WalletError(str(exc)) from exc
        return "Bonifico registrato: il saldo del wallet è stato scalato"
    if not reason:
        raise WalletError("Scrivi il motivo: resterà nello storico del cliente")
    sign = 1 if op == "accredito" else -1
    if sign < 0:
        # Lock the client and never take out more than the wallet holds.
        db.execute(select(Client.id).where(Client.id == client.id).with_for_update())
        balance = core.client_balance(db, client.id)
        if amount_cents > balance:
            raise WalletError(f"Lo storno supera il saldo del wallet ({format_euro(balance)})")
    label = "Accredito manuale" if op == "accredito" else "Storno manuale"
    db.add(LedgerEntry(client_id=client.id, kind="RETTIFICA", amount_cents=sign * amount_cents,
                       description=f"{label}: {reason}", created_by=user_id))
    core.audit(db, user_id, f"wallet.{op}", "client", client.id, ip=ip, importo=sign * amount_cents, motivo=reason)
    return f"{label} registrato sul wallet di {client.display_name}"
