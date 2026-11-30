"""Numbers for the admin dashboard and the statistics page."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Client, Distribution, Payout, UnitAssignment
from app.services import charts, core, wallet
from app.services.calc import format_euro, format_unit_value, period_label
from app.services.clients import pending_query


def _short(d: date) -> str:
    return d.strftime("%m/%y")


def overview(db: Session) -> dict:
    holdings = core.all_holdings(db)
    held = {cid: u for cid, u in holdings.items() if u > 0}
    total_units = sum(held.values())
    confirmed = db.scalars(select(Distribution).where(Distribution.status == "CONFERMATA")
                           .order_by(Distribution.period)).all()
    t = wallet.totals(db)
    recent = confirmed[-6:]
    avg_uv = (sum((d.unit_value for d in recent), Decimal(0)) / len(recent)) if recent else Decimal(0)
    month_ago = utcnow() - timedelta(days=30)
    regs_30 = db.scalar(select(func.count()).select_from(Client).where(Client.registered_at >= month_ago)) or 0
    pending = db.scalar(select(func.count()).select_from(pending_query().subquery())) or 0
    clients_total = db.scalar(select(func.count()).select_from(Client)) or 0
    active = db.scalar(select(func.count()).select_from(Client).where(Client.active.is_(True))) or 0
    trend = None
    if len(confirmed) >= 2 and confirmed[-2].unit_value:
        trend = float((confirmed[-1].unit_value - confirmed[-2].unit_value) / confirmed[-2].unit_value * 100)
    return {
        "units": total_units,
        "holders": len(held),
        "clients": clients_total,
        "active": active,
        "suspended": clients_total - active,
        "pending": pending,
        "regs_30": regs_30,
        "months": len(confirmed),
        "last": confirmed[-1] if confirmed else None,
        "trend": trend,
        "avg_unit_value": avg_uv,
        "carry": confirmed[-1].residual_cents if confirmed else 0,
        "avg_per_holder": (t["earned"] // len(held)) if held else 0,
        **{f"w_{k}": v for k, v in t.items()},
    }


def series(db: Session) -> dict:
    confirmed = db.scalars(select(Distribution).where(Distribution.status == "CONFERMATA")
                           .order_by(Distribution.period)).all()
    distributed = [charts.Point(_short(d.period), d.distributed_cents, f"{d.distributed_cents // 100:,}€".replace(",", "."),
                                f"{period_label(d.period)}: {format_euro(d.distributed_cents)}") for d in confirmed]
    unit_value = [charts.Point(_short(d.period), float(d.unit_value), format_unit_value(d.unit_value),
                               f"{period_label(d.period)}: {format_unit_value(d.unit_value)} per IBRU") for d in confirmed]

    # IBRU in circulation at the end of each of the last 12 months
    moves = db.execute(select(UnitAssignment.created_at, UnitAssignment.units).order_by(UnitAssignment.created_at)).all()
    months = _last_months(12)
    circulation, running, i = [], 0, 0
    for m in months:
        end = _next_month(m)
        while i < len(moves) and moves[i][0].date() < end:
            running += moves[i][1]
            i += 1
        circulation.append(charts.Point(_short(m), running, f"{running:,}".replace(",", "."),
                                        f"{period_label(m)}: {running} IBRU"))

    regs = Counter((r.year, r.month) for r in db.scalars(select(Client.registered_at).where(Client.registered_at.is_not(None))))
    registrations = [charts.Point(_short(m), regs.get((m.year, m.month), 0), str(regs.get((m.year, m.month), 0)),
                                  f"{period_label(m)}: {regs.get((m.year, m.month), 0)} iscritti") for m in months[-6:]]

    paid = defaultdict(int)
    for p in db.scalars(select(Payout).where(Payout.status == "ESEGUITO")):
        paid[(p.paid_on.year, p.paid_on.month)] += p.amount_cents
    payouts = [charts.Point(_short(m), paid.get((m.year, m.month), 0), f"{paid.get((m.year, m.month), 0) // 100}€",
                            f"{period_label(m)}: {format_euro(paid.get((m.year, m.month), 0))}") for m in months[-6:]]
    return {
        "distributed": charts.bars(distributed),
        "unit_value": charts.line(unit_value),
        "circulation": charts.line(circulation, zero=True),
        "registrations": charts.bars(registrations),
        "payouts": charts.bars(payouts),
    }


def holders(db: Session, limit: int = 10) -> dict:
    holdings = {cid: u for cid, u in core.all_holdings(db).items() if u > 0}
    total = sum(holdings.values())
    top_ids = sorted(holdings, key=lambda c: -holdings[c])[:limit]
    clients = {c.id: c for c in db.scalars(select(Client).where(Client.id.in_(top_ids or [0])))}
    balances = core.all_balances(db)
    top = [{"client": clients[cid], "units": holdings[cid], "pct": holdings[cid] * 100 / total if total else 0,
            "balance": balances.get(cid, 0)} for cid in top_ids]
    buckets = [("1–5", 1, 5), ("6–20", 6, 20), ("21–100", 21, 100), ("oltre 100", 101, 10**12)]
    parts = [(label, sum(1 for u in holdings.values() if lo <= u <= hi)) for label, lo, hi in buckets]
    return {
        "top": top,
        "top_share": sum(t["pct"] for t in top),
        "buckets": charts.donut(parts),
        "count": len(holdings),
    }


def todo(db: Session) -> list[dict]:
    """The admin's to-do list: what needs a decision now."""
    items = []
    pending = db.scalar(select(func.count()).select_from(pending_query().subquery())) or 0
    if pending:
        items.append({"kind": "warn", "text": f"{pending} {'iscritto attende' if pending == 1 else 'iscritti attendono'} le IBRU",
                      "href": "/clienti?stato=da_assegnare", "cta": "Assegna"})
    for d in db.scalars(select(Distribution).where(Distribution.status == "BOZZA").order_by(Distribution.period)):
        items.append({"kind": "warn", "text": f"Bozza {period_label(d.period)} da confermare ({format_euro(d.profit_cents)})",
                      "href": f"/distribuzioni/{d.id}", "cta": "Apri"})
    threshold = core.get_int_setting(db, "min_payout_cents")
    balances = core.all_balances(db)
    due = [cid for cid, b in balances.items() if b >= threshold]
    if due:
        items.append({"kind": "info", "text": f"{len(due)} clienti hanno almeno {format_euro(threshold)} da ricevere "
                                              f"({format_euro(sum(balances[c] for c in due))})",
                      "href": "/pagamenti", "cta": "Paga"})
        no_iban = db.scalar(select(func.count()).select_from(Client).where(Client.id.in_(due), Client.iban == "")) or 0
        if no_iban:
            items.append({"kind": "err", "text": f"{no_iban} di loro senza IBAN: non possono ricevere il bonifico SEPA",
                          "href": "/pagamenti", "cta": "Vedi"})
    last = db.scalar(select(Distribution).where(Distribution.status == "CONFERMATA").order_by(Distribution.period.desc()).limit(1))
    prev_month = _last_months(2)[0]
    if not last or last.period < prev_month:
        has_draft = db.scalar(select(Distribution.id).where(Distribution.period == prev_month, Distribution.status == "BOZZA"))
        if not has_draft:
            items.append({"kind": "info", "text": f"Manca la distribuzione di {period_label(prev_month)}",
                          "href": "/simulatore", "cta": "Simula"})
    return items


def _last_months(n: int) -> list[date]:
    today = date.today()
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return list(reversed(out))


def _next_month(d: date) -> date:
    return date(d.year + (d.month == 12), 1 if d.month == 12 else d.month + 1, 1)
