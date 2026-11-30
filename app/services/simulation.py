"""What-if: how a given amount would be split among the clients today.

Uses exactly the same allocation as a real distribution (calc.allocate on
the current holdings of active clients), so what you see is what you get
when you confirm. Writes nothing."""

from dataclasses import dataclass, field
from decimal import Decimal
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Client
from app.services import core, distributions
from app.services.calc import allocate


@dataclass
class SimRow:
    client: Client
    units: int
    share_pct: float
    amount_cents: int
    balance_now: int
    balance_after: int
    hypothetical: bool = False      # pending client given IBRU only in this simulation


@dataclass
class Simulation:
    amount_cents: int
    carry_cents: int
    distributable_cents: int
    total_units: int
    unit_value: Decimal
    distributed_cents: int
    residual_cents: int
    rows: list[SimRow] = field(default_factory=list)
    min_cents: int = 0
    max_cents: int = 0
    median_cents: int = 0
    hypothetical_clients: int = 0

    @property
    def beneficiaries(self) -> int:
        return len(self.rows)


def total_units(db: Session) -> int:
    return sum(u for u in core.all_holdings(db).values() if u > 0)


def current_carry(db: Session) -> int:
    last = distributions.last_confirmed(db)
    return last.residual_cents if last else 0


def run(db: Session, amount_cents: int, *, include_carry: bool = True, pending_units: int = 0) -> Simulation:
    """`pending_units`: what-if, give that many IBRU to every registered client
    still waiting, only inside this simulation."""
    if amount_cents < 0:
        raise ValueError("L'importo non può essere negativo")
    carry = current_carry(db) if include_carry else 0
    holdings = dict(core.all_holdings(db))
    hypo: set[int] = set()
    if pending_units > 0:
        from app.services.clients import pending_query
        for cid in db.scalars(pending_query().with_only_columns(Client.id)):
            holdings[cid] = pending_units
            hypo.add(cid)
    alloc = allocate(amount_cents + carry, holdings)
    balances = core.all_balances(db)
    clients = {c.id: c for c in db.scalars(select(Client).where(Client.id.in_(list(alloc.amounts) or [0])))}
    rows = [SimRow(client=clients[cid], units=holdings[cid],
                   share_pct=holdings[cid] * 100 / alloc.total_units if alloc.total_units else 0,
                   amount_cents=amt, balance_now=balances.get(cid, 0), balance_after=balances.get(cid, 0) + amt,
                   hypothetical=cid in hypo)
            for cid, amt in alloc.amounts.items()]
    rows.sort(key=lambda r: (-r.units, r.client.display_name.lower()))
    sim = Simulation(amount_cents=amount_cents, carry_cents=carry, distributable_cents=alloc.distributable_cents,
                     total_units=alloc.total_units, unit_value=alloc.unit_value,
                     distributed_cents=alloc.distributed_cents, residual_cents=alloc.residual_cents, rows=rows,
                     hypothetical_clients=len(hypo))
    if rows:
        amounts = [r.amount_cents for r in rows]
        sim.min_cents, sim.max_cents, sim.median_cents = min(amounts), max(amounts), int(median(amounts))
    return sim


def amount_for_unit_value(db: Session, euro_per_unit: Decimal) -> int:
    """Inverse: how much to distribute so that 1 IBRU is worth `euro_per_unit`."""
    return int((euro_per_unit * 100 * total_units(db)).to_integral_value())
