"""Simulator, wallet and every page rendered end to end (real Postgres, *_test)."""

import os
import re
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL.rstrip("/").endswith("_test"), reason="TEST_DATABASE_URL (…_test) not set")


@pytest.fixture()
def db():
    from app import models  # noqa: F401
    from app.db import Base
    engine = create_engine(URL)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        from app.models import User
        s.add(User(id=1, email="a@test", name="Admin Test", password_hash="x"))
        s.commit()
        yield s
    engine.dispose()


def _seed(db):
    from app.services import clients, distributions, payouts
    a = clients.create(db, clients.ClientInput(last_name="Alfa", loss_cents=150_000, iban="IT60X0542811101000000123456"),
                       grant_units=True, user_id=1)   # 3 IBRU
    b = clients.create(db, clients.ClientInput(last_name="Beta", loss_cents=350_000), grant_units=True, user_id=1)  # 7 IBRU
    db.commit()
    d = distributions.create_draft(db, period=date(2026, 9, 1), profit_cents=100_001, note="", user_id=1)
    db.commit()
    distributions.confirm(db, d.id, user_id=1)
    db.commit()
    payouts.register(db, a, amount_cents=20_000, paid_on=date(2026, 10, 5), method="BONIFICO", reference="CRO1",
                     note="", user_id=1)
    db.commit()
    return a, b


def test_simulation_matches_real_allocation(db):
    from app.services import simulation
    a, b = _seed(db)
    sim = simulation.run(db, 50_000)              # + 1 cent carried from September
    assert sim.carry_cents == 1 and sim.total_units == 10
    assert {r.client.id: r.amount_cents for r in sim.rows} == {a.id: 15_000, b.id: 35_000}
    assert sim.residual_cents == 1 and sim.distributed_cents == 50_000
    assert sim.rows[0].client.id == b.id         # biggest holder first
    assert simulation.run(db, 50_000, include_carry=False).carry_cents == 0
    assert simulation.amount_for_unit_value(db, __import__("decimal").Decimal("12.5")) == 12_500


def test_wallet_totals_and_transactions(db):
    from app.services import wallet
    a, _ = _seed(db)
    w = wallet.for_client(db, a)
    assert w.credited_cents == 30_000 and w.paid_cents == 20_000 and w.balance_cents == 10_000
    assert w.units == 3 and round(w.share_pct) == 30
    kinds = [t.kind for t in reversed(w.tx)]
    assert kinds == ["ASSEGNAZIONE", "ACCREDITO", "PAGAMENTO"]
    assert w.tx[0].balance_cents == 10_000
    t = wallet.totals(db)
    assert t["earned"] == 100_000 and t["paid"] == 20_000 and t["owed"] == 80_000


def test_every_page_renders(db, monkeypatch):
    """Admin and client pages answer 200 with the real templates."""
    from fastapi.testclient import TestClient

    from app import db as appdb
    from app.main import app
    from app.models import User
    from app.routes.auth import hasher
    a, _ = _seed(db)
    u = db.get(User, 1)
    u.password_hash = hasher.hash("adminpassword1")
    a.email, a.mamify_id = "alfa@test", "m-alfa"
    db.commit()
    engine = create_engine(URL)
    from sqlalchemy.orm import sessionmaker
    monkeypatch.setattr(appdb, "_engine", engine)
    monkeypatch.setattr(appdb, "_SessionLocal", sessionmaker(engine, expire_on_commit=False))
    c = TestClient(app, base_url="https://testserver")

    def login(email, pw):
        c.cookies.clear()
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/admin").text).group(1)
        return c.post("/login", data={"csrf": tok, "email": email, "password": pw}, follow_redirects=False)

    def mamify_login(mamify_id):
        from app.services import clients as csvc
        from app.services import mamify
        c.cookies.clear()
        state = re.search(r"state=([^&]+)", c.get("/accedi-mamify", follow_redirects=False).headers["location"]).group(1)
        monkeypatch.setattr(mamify, "exchange_code", lambda code, verifier: "tok")
        monkeypatch.setattr(mamify, "fetch_profile", lambda token: csvc.MamifyProfile(mamify_id=mamify_id))
        return c.get(f"/auth/mamify/callback?code=x&state={state}", follow_redirects=False)

    assert login("a@test", "adminpassword1").headers["location"] == "/"
    for url in ["/", "/statistiche", "/simulatore", "/simulatore?importo=1.000,00", "/simulatore?valore=2,5",
                "/movimenti", "/movimenti?tipo=denaro&q=alfa", "/movimenti.csv", "/clienti", "/clienti?stato=da_assegnare",
                f"/clienti/{a.id}", f"/clienti/{a.id}?tipo=ibru", f"/clienti/{a.id}/movimenti.csv", "/distribuzioni",
                "/distribuzioni/1", "/distribuzioni/nuova?periodo=2026-10&utile=1.000,00",
                "/simulatore?importo=500,00&attesa=3", "/simulatore?importo=25000%2C00&attesa=", "/simulatore?importo=1,00&attesa=x", "/movimenti?op=storno&cliente=1&importo=1,00&motivo=x",
                "/clienti?vista=tabella", "/clienti?vista=righe", f"/clienti/{a.id}?op=storno&importo=1,00",
                f"/clienti/{a.id}?pt=2&pd=9&pp=3&pi=2", "/movimenti?page=7", "/simulatore?importo=10,00&p=4",
                "/distribuzioni/1?bq=alfa&nuovi=1&p=2", "/distribuzioni?page=3", "/pagamenti?dq=beta&pd=2&ph=5",
                "/pagamenti", "/registro", "/impostazioni"]:
        r = c.get(url)
        assert r.status_code == 200, (url, r.status_code, r.text[:500])
    assert "1 IBRU" in c.get("/simulatore?importo=1.000,00").text
    for url in ["/clienti/export.xlsx", "/movimenti.xlsx", f"/clienti/{a.id}/movimenti.xlsx", "/distribuzioni/export.xlsx",
                "/distribuzioni/1/export.xlsx", "/pagamenti/da-pagare.xlsx", "/statistiche.xlsx",
                "/simulatore.xlsx?importo=100,00", "/simulatore.xlsx?importo=100,00&attesa="]:
        r = c.get(url)
        assert r.status_code == 200 and r.content[:2] == b"PK", url   # a real xlsx (zip)
    for url in ["/login", "/registrati", "/admin"]:
        assert "Mamify" in TestClient(app, base_url="https://testserver").get(url).text
    assert mamify_login("m-alfa").headers["location"] == "/area"
    for url in ["/area", "/area/distribuzioni", "/area/wallet", "/area/profilo", "/area/estratto",
                "/area/wallet?page=9", "/area/distribuzioni?p=4"]:
        r = c.get(url)
        assert r.status_code == 200, (url, r.status_code, r.text[:500])
    assert c.get("/simulatore", follow_redirects=False).headers["location"] == "/area"
    assert c.get("/area/wallet.xlsx").content[:2] == b"PK"
    assert "wa.me/351914313866" in c.get("/area").text
    assert c.get("/movimenti.xlsx", follow_redirects=False).headers["location"] == "/area"


def test_distribution_insights(db):
    from app.services import dist_view, distributions
    from app.models import Distribution
    from sqlalchemy import select
    a, b = _seed(db)
    d2 = distributions.create_draft(db, period=date(2026, 10, 1), profit_cents=50_000, note="", user_id=1)
    db.commit()
    distributions.confirm(db, d2.id, user_id=1)
    db.commit()
    raw = [(ln.client, ln.units, ln.amount_cents) for ln in d2.lines]
    ins = dist_view.insights(db, d2, raw, d2.total_units)
    assert ins.beneficiaries == 2 and ins.prev.period == date(2026, 9, 1)
    assert ins.lines[0].client.id == b.id and ins.lines[0].rank == 1
    assert ins.lines[0].delta_cents == 35_000 - 70_000 and ins.new_count == 0
    assert 0 < ins.gini < 1 and ins.top1_pct == 70
    net = dist_view.network(ins.lines)
    assert len(net["nodes"]) == 2 and net["other"] is None
    assert sum(s["pct"] for s in dist_view.share_strip(ins.lines)) == 100
    assert [h["kind"] for h in dist_view.history(db, d2)] == ["bozza", "conferma"]
    rows = db.scalars(select(Distribution)).all()
    cal = dist_view.calendar(rows)
    assert len(cal) == 12 and any(m["state"] == "confermata" for m in cal)
    assert dist_view.gini([5, 5, 5]) == 0


def test_manual_wallet_operations(db):
    from app.services import core, wallet
    a, _ = _seed(db)                                     # balance 10.000 cents
    wallet.manual(db, a, op="accredito", amount_cents=2_500, reason="mancava un accredito", user_id=1)
    wallet.manual(db, a, op="storno", amount_cents=1_000, reason="importo sbagliato", user_id=1)
    wallet.manual(db, a, op="bonifico", amount_cents=4_000, reason="", user_id=1, paid_on=date(2026, 11, 2),
                  reference="CRO9")
    db.commit()
    assert core.client_balance(db, a.id) == 10_000 + 2_500 - 1_000 - 4_000
    w = wallet.for_client(db, a)
    assert w.adjust_cents == 1_500 and w.paid_cents == 24_000
    with pytest.raises(wallet.WalletError):
        wallet.manual(db, a, op="storno", amount_cents=100, reason="  ", user_id=1)      # reason required
    with pytest.raises(wallet.WalletError):
        wallet.manual(db, a, op="bonifico", amount_cents=999_999, reason="", user_id=1, paid_on=date(2026, 11, 2))
    with pytest.raises(wallet.WalletError):
        wallet.manual(db, a, op="altro", amount_cents=100, reason="x", user_id=1)


def test_simulation_what_if_pending(db):
    from app.services import clients, simulation
    _seed(db)
    p, _ = clients.mamify_login(db, clients.MamifyProfile(mamify_id="m-p", first_name="P", last_name="Attesa",
                                                          email="p@test.it"))
    db.commit()
    sim = simulation.run(db, 10_000, include_carry=False, pending_units=10)
    assert sim.total_units == 20 and sim.hypothetical_clients == 1
    row = next(r for r in sim.rows if r.client.id == p.id)
    assert row.hypothetical and row.amount_cents == 5_000
    # nothing was written
    from app.services import core
    assert core.client_units(db, p.id) == 0 and core.client_balance(db, p.id) == 0


def test_client_updates_iban_and_tax_code(db):
    from app.models import AuditLog
    from app.services import clients
    a, b = _seed(db)
    b.tax_code = "BTABTA80A01H501X"
    db.commit()
    changed = clients.update_own_contacts(db, a, phone="333", iban="it60 x054 2811 1010 0000 0123 456",
                                          tax_code="rssmra80a01h501u")
    db.commit()
    assert set(changed) == {"phone", "tax_code"}          # same IBAN as before: not a change
    assert a.tax_code == "RSSMRA80A01H501U"
    a.iban = ""
    db.commit()
    assert "iban" in clients.update_own_contacts(db, a, phone="333", iban="IT60X0542811101000000123456", tax_code=a.tax_code)
    db.commit()
    assert db.query(AuditLog).filter(AuditLog.action == "cliente.iban_cambiato").count() == 1
    for bad in [{"iban": "IT00 1234"}, {"tax_code": "ABC"}, {"tax_code": "BTABTA80A01H501X"}]:
        with pytest.raises(clients.ClientError):
            clients.update_own_contacts(db, a, phone="333", **({"iban": a.iban, "tax_code": a.tax_code} | bad))
        db.rollback()
