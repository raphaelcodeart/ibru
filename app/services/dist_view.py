"""Insights for the distribution pages: who received what across the client
network, concentration, comparison with the previous month, a radial
network layout and the monthly calendar. Read-only."""

import math
from dataclasses import dataclass, field
from datetime import date
from statistics import median

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Client, Distribution, DistributionLine, User
from app.services import core


@dataclass
class Line:
    client: Client
    units: int
    amount_cents: int
    share_pct: float
    rank: int = 0
    prev_cents: int | None = None   # same client in the previous confirmed month
    balance_cents: int = 0          # wallet today

    @property
    def is_new(self) -> bool:
        return self.prev_cents is None

    @property
    def delta_cents(self) -> int | None:
        return None if self.prev_cents is None else self.amount_cents - self.prev_cents


@dataclass
class Insights:
    lines: list[Line]
    prev: Distribution | None
    beneficiaries: int = 0
    min_cents: int = 0
    max_cents: int = 0
    median_cents: int = 0
    avg_cents: int = 0
    top1_pct: float = 0.0
    top5_pct: float = 0.0
    top10pct_share: float = 0.0     # share received by the top 10% of clients
    gini: float = 0.0
    new_count: int = 0
    gone: list[Client] = field(default_factory=list)   # received last month, not this one
    still_owed_cents: int = 0       # what the beneficiaries still have in their wallets today
    deltas: dict = field(default_factory=dict)          # vs previous month, in %


def _pct(a, b) -> float | None:
    return None if not b else float((a - b) * 100 / b)


def previous(db: Session, d: Distribution) -> Distribution | None:
    return db.scalar(select(Distribution).where(Distribution.status == "CONFERMATA", Distribution.period < d.period)
                     .order_by(Distribution.period.desc()).limit(1))


def insights(db: Session, d: Distribution, raw: list[tuple[Client, int, int]], total_units: int) -> Insights:
    prev = previous(db, d)
    prev_amounts = {}
    if prev:
        prev_amounts = dict(db.execute(select(DistributionLine.client_id, DistributionLine.amount_cents)
                                       .where(DistributionLine.distribution_id == prev.id)).all())
    balances = core.all_balances(db)
    lines = [Line(client=c, units=u, amount_cents=a, share_pct=(u * 100 / total_units) if total_units else 0,
                  prev_cents=prev_amounts.get(c.id), balance_cents=balances.get(c.id, 0)) for c, u, a in raw]
    lines.sort(key=lambda ln: (-ln.amount_cents, ln.client.display_name.lower()))
    for i, ln in enumerate(lines, 1):
        ln.rank = i
    ins = Insights(lines=lines, prev=prev)
    amounts = [ln.amount_cents for ln in lines if ln.amount_cents > 0]
    total = sum(amounts)
    ins.beneficiaries = len(amounts)
    if amounts:
        ins.min_cents, ins.max_cents = min(amounts), max(amounts)
        ins.median_cents, ins.avg_cents = int(median(amounts)), total // len(amounts)
        ins.top1_pct = amounts[0] * 100 / total if total else 0
        ins.top5_pct = sum(amounts[:5]) * 100 / total if total else 0
        k = max(1, math.ceil(len(amounts) * 0.10))
        ins.top10pct_share = sum(amounts[:k]) * 100 / total if total else 0
        ins.gini = gini(amounts)
    ins.new_count = sum(1 for ln in lines if ln.is_new and prev)
    if prev:
        here = {ln.client.id for ln in lines}
        gone_ids = [cid for cid in prev_amounts if cid not in here]
        ins.gone = list(db.scalars(select(Client).where(Client.id.in_(gone_ids or [0]))))
        ins.deltas = {
            "profit": _pct(d.profit_cents, prev.profit_cents),
            "unit_value": _pct(d.unit_value, prev.unit_value) if d.status != "BOZZA" else None,
            "beneficiaries": ins.beneficiaries - sum(1 for v in prev_amounts.values() if v > 0),
        }
    ins.still_owed_cents = sum(max(ln.balance_cents, 0) for ln in lines)
    return ins


def gini(values: list[int]) -> float:
    """0 = everyone gets the same, 1 = one client gets everything."""
    xs = sorted(values)
    n, s = len(xs), sum(xs)
    if n < 2 or s == 0:
        return 0.0
    cum = sum((i + 1) * x for i, x in enumerate(xs))
    return (2 * cum) / (n * s) - (n + 1) / n


# --- radial network ------------------------------------------------------------

def network(lines: list[Line], width: int = 760, height: int = 500, inner: int = 10, outer: int = 26) -> dict:
    """Center = the distribution; around it the clients, the biggest on the inner
    ring. Node area ~ amount, link width ~ share. Beyond inner+outer clients one
    node groups the rest."""
    cx, cy = width / 2, height / 2
    data = [ln for ln in lines if ln.amount_cents > 0]
    shown, rest = data[:inner + outer], data[inner + outer:]
    peak = max((ln.amount_cents for ln in data), default=1) or 1
    top_share = max((ln.share_pct for ln in data), default=1) or 1
    nodes = []
    rings = [(shown[:inner], min(width, height) * 0.25, -90), (shown[inner:], min(width, height) * 0.41, -90 + 7)]
    for ring, radius, start in rings:
        n = len(ring)
        for i, ln in enumerate(ring):
            ang = math.radians(start + 360 * i / max(n, 1))
            r = 7 + 21 * math.sqrt(ln.amount_cents / peak)
            x, y = cx + radius * math.cos(ang), cy + radius * math.sin(ang)
            initials = (ln.client.first_name[:1] + ln.client.last_name[:1]).upper() or ln.client.display_name[:2].upper()
            nodes.append({"x": round(x, 1), "y": round(y, 1), "r": round(r, 1), "line": ln, "initials": initials,
                          "w": round(0.8 + 5.5 * ln.share_pct / top_share, 2),
                          "lx": round(cx + (radius + r + 14) * math.cos(ang), 1),
                          "ly": round(cy + (radius + r + 14) * math.sin(ang), 1),
                          "anchor": "start" if math.cos(ang) > 0.2 else ("end" if math.cos(ang) < -0.2 else "middle"),
                          "label": ring is rings[0][0] and i < 6})
    other = None
    if rest:
        other = {"x": round(cx, 1), "y": round(cy + min(width, height) * 0.41, 1), "count": len(rest),
                 "cents": sum(ln.amount_cents for ln in rest)}
    return {"w": width, "h": height, "cx": cx, "cy": cy, "nodes": nodes, "other": other}


def share_strip(lines: list[Line], top: int = 8) -> list[dict]:
    data = [ln for ln in lines if ln.amount_cents > 0]
    total = sum(ln.amount_cents for ln in data) or 1
    out = [{"label": ln.client.display_name, "pct": ln.amount_cents * 100 / total, "cents": ln.amount_cents,
            "href": f"/clienti/{ln.client.id}", "i": i} for i, ln in enumerate(data[:top])]
    rest = data[top:]
    if rest:
        cents = sum(ln.amount_cents for ln in rest)
        out.append({"label": f"altri {len(rest)} clienti", "pct": cents * 100 / total, "cents": cents, "href": "",
                    "i": "rest"})
    return out


def histogram(lines: list[Line], bins: int = 6) -> list[dict]:
    """How many clients received how much (amount ranges)."""
    amounts = [ln.amount_cents for ln in lines if ln.amount_cents > 0]
    if not amounts:
        return []
    lo, hi = min(amounts), max(amounts)
    if lo == hi:
        return [{"from": lo, "to": hi, "count": len(amounts), "pct": 100.0}]
    step = (hi - lo) / bins
    counts = [0] * bins
    for a in amounts:
        counts[min(bins - 1, int((a - lo) / step))] += 1
    peak = max(counts)
    return [{"from": int(lo + i * step), "to": int(lo + (i + 1) * step), "count": c, "pct": c * 100 / peak}
            for i, c in enumerate(counts)]


def history(db: Session, d: Distribution) -> list[dict]:
    """Life of the distribution from the audit log (who did what and when)."""
    rows = db.execute(select(AuditLog, User).outerjoin(User, User.id == AuditLog.user_id)
                      .where(AuditLog.entity == "distribution", AuditLog.entity_id == str(d.id))
                      .order_by(AuditLog.id)).all()
    labels = {"distribuzione.bozza": "Bozza creata", "distribuzione.modifica": "Bozza modificata",
              "distribuzione.conferma": "Confermata e accreditata", "distribuzione.annulla": "Annullata"}
    return [{"at": a.created_at, "label": labels.get(a.action, a.action), "who": u.name if u else "",
             "kind": a.action.split(".")[-1], "detail": a.detail} for a, u in rows]


# --- list page ---------------------------------------------------------------

def beneficiaries_by_distribution(db: Session) -> dict[int, int]:
    return dict(db.execute(select(DistributionLine.distribution_id, func.count())
                           .where(DistributionLine.amount_cents > 0)
                           .group_by(DistributionLine.distribution_id)).all())


def calendar(rows: list[Distribution], months: int = 12) -> list[dict]:
    """Last `months` months (oldest first) with the state of each one."""
    live = {(d.period.year, d.period.month): d for d in rows if d.status != "ANNULLATA"}
    today = date.today()
    y, m = today.year, today.month
    out = []
    for _ in range(months):
        d = live.get((y, m))
        current = (y, m) == (today.year, today.month)
        out.append({"period": date(y, m, 1), "d": d,
                    "state": d.status.lower() if d else ("corrente" if current else "mancante")})
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return list(reversed(out))
