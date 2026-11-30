"""What a client sees in their own area: their IBRU, what each month paid them,
what has been paid out and the trend of the IBRU value.

Company-wide totals (total profit, total IBRU) are deliberately not exposed:
a client only sees the value of one IBRU and their own share."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Client, Distribution, DistributionLine, LedgerEntry, Payout, UnitAssignment
from app.services import core


@dataclass
class Month:
    period: date
    unit_value: Decimal
    units: int = 0
    amount_cents: int = 0
    cumulative_cents: int = 0


@dataclass
class Summary:
    units: int
    balance_cents: int
    received_cents: int
    paid_cents: int
    months: list[Month] = field(default_factory=list)       # oldest first, every confirmed month
    my_months: list[Month] = field(default_factory=list)    # months in which the client took part
    payouts: list[Payout] = field(default_factory=list)
    assignments: list[UnitAssignment] = field(default_factory=list)
    last: Month | None = None
    best: Month | None = None
    avg_unit_value: Decimal = Decimal(0)                     # last 6 months
    estimate_cents: int = 0                                  # units x avg unit value
    trend_pct: float | None = None                           # last vs previous month, value per IBRU
    year_cents: int = 0                                      # received in the last 12 months
    first_assignment: date | None = None


def summary(db: Session, client: Client) -> Summary:
    dists = db.scalars(select(Distribution).where(Distribution.status == "CONFERMATA")
                       .order_by(Distribution.period)).all()
    lines = {line.distribution_id: line for line in db.scalars(
        select(DistributionLine).join(Distribution)
        .where(DistributionLine.client_id == client.id, Distribution.status == "CONFERMATA"))}
    payouts = db.scalars(select(Payout).where(Payout.client_id == client.id, Payout.status == "ESEGUITO")
                         .order_by(Payout.paid_on.desc(), Payout.id.desc())).all()
    assignments = db.scalars(select(UnitAssignment).where(UnitAssignment.client_id == client.id)
                             .order_by(UnitAssignment.id)).all()
    balance = core.client_balance(db, client.id)
    received = int(sum(e.amount_cents for e in db.scalars(
        select(LedgerEntry).where(LedgerEntry.client_id == client.id, LedgerEntry.distribution_id.is_not(None)))))

    s = Summary(units=core.client_units(db, client.id), balance_cents=balance, received_cents=received,
                paid_cents=sum(p.amount_cents for p in payouts), payouts=list(payouts), assignments=list(assignments))
    running = 0
    for d in dists:
        line = lines.get(d.id)
        m = Month(period=d.period, unit_value=d.unit_value)
        if line:
            m.units, m.amount_cents = line.units, line.amount_cents
            running += line.amount_cents
            m.cumulative_cents = running
            s.my_months.append(m)
        else:
            m.cumulative_cents = running
        s.months.append(m)

    if s.months:
        recent = s.months[-6:]
        s.avg_unit_value = sum((m.unit_value for m in recent), Decimal(0)) / len(recent)
        s.estimate_cents = int(s.avg_unit_value * s.units * 100)
        if len(s.months) >= 2 and s.months[-2].unit_value:
            prev, cur = s.months[-2].unit_value, s.months[-1].unit_value
            s.trend_pct = float((cur - prev) / prev * 100)
    if s.my_months:
        s.last = s.my_months[-1]
        s.best = max(s.my_months, key=lambda m: m.amount_cents)
        s.year_cents = sum(m.amount_cents for m in s.my_months[-12:])
    positive = [a for a in assignments if a.units > 0]
    if positive:
        s.first_assignment = positive[0].created_at.date()
    return s


# --- tiny server-side charts (no JS, no external library) --------------------

def bar_chart(months: list[Month], width: int = 640, height: int = 200, pad: int = 28) -> dict:
    """Bars for the client's monthly amounts, last 12 months."""
    data = months[-12:]
    if not data:
        return {"bars": [], "width": width, "height": height}
    peak = max(m.amount_cents for m in data) or 1
    slot = (width - pad) / len(data)
    bw = min(42.0, slot * 0.62)
    bars = []
    for i, m in enumerate(data):
        h = (height - pad - 18) * m.amount_cents / peak
        x = pad / 2 + i * slot + (slot - bw) / 2
        bars.append({"x": round(x, 1), "y": round(height - pad - h, 1), "w": round(bw, 1), "h": round(max(h, 1.5), 1),
                     "cx": round(x + bw / 2, 1), "m": m, "top": m is data[-1]})
    return {"bars": bars, "width": width, "height": height, "base": height - pad}


def line_chart(months: list[Month], width: int = 640, height: int = 200, pad: int = 28) -> dict:
    """Line of the value of one IBRU, last 12 months."""
    data = months[-12:]
    if not data:
        return {"points": [], "width": width, "height": height}
    vals = [float(m.unit_value) for m in data]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or (hi or 1)
    lo = max(0.0, lo - span * 0.25)
    hi = hi + span * 0.15
    step = (width - pad * 2) / max(1, len(data) - 1)
    pts = []
    for i, (m, v) in enumerate(zip(data, vals)):
        x = pad + (i * step if len(data) > 1 else (width - pad * 2) / 2)
        y = 14 + (height - pad - 14) * (1 - (v - lo) / (hi - lo or 1))
        pts.append({"x": round(x, 1), "y": round(y, 1), "m": m})
    path = " ".join(f"{'M' if i == 0 else 'L'}{p['x']},{p['y']}" for i, p in enumerate(pts))
    area = f"{path} L{pts[-1]['x']},{height - pad} L{pts[0]['x']},{height - pad} Z"
    return {"points": pts, "path": path, "area": area, "width": width, "height": height, "base": height - pad}
