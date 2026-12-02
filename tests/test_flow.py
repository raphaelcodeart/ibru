"""End to end on a real Postgres: clients -> IBRU -> monthly distributions -> payouts.

Runs only against a database whose name ends in `_test` (it is wiped)."""

import os
from datetime import date

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL.rstrip("/").endswith("_test"), reason="TEST_DATABASE_URL (…_test) not set")


@pytest.fixture()
def db():
    from app.db import Base
    from app import models  # noqa: F401

    engine = create_engine(URL)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        from app.models import User
        s.add(User(id=1, email="a@test", name="Admin", password_hash="x"))
        s.commit()
        yield s
    engine.dispose()


def _client(db, last, loss_eur, **kw):
    from app.services import clients
    data = clients.ClientInput(last_name=last, loss_cents=loss_eur * 100, **kw)
    return clients.create(db, data, grant_units=True, user_id=1)


def test_brief_example_and_full_cycle(db):
    from app.models import LedgerEntry
    from app.services import core, distributions, payouts

    mario = _client(db, "Rossi", 3000, iban="IT60X0542811101000000123456")      # 6 IBRU
    _client(db, "Bianchi", 497_000)                                               # 994 IBRU
    db.commit()
    assert core.client_units(db, mario.id) == 6
    assert sum(core.all_holdings(db).values()) == 1000

    # Month 1: 10.000 € over 1.000 IBRU -> 10 € each; Mario 60 €.
    d1 = distributions.create_draft(db, period=date(2026, 10, 1), profit_cents=1_000_000, note="", user_id=1)
    db.commit()
    distributions.confirm(db, d1.id, user_id=1)
    db.commit()
    assert str(d1.unit_value.normalize()) == "1E+1"
    assert core.client_balance(db, mario.id) == 6000
    assert d1.residual_cents == 0

    # Confirming twice is refused (idempotent), and the credit exists once.
    with pytest.raises(distributions.DistributionError):
        distributions.confirm(db, d1.id, user_id=1)
    db.rollback()
    n = db.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.kind == "ACCREDITO",
                                                                        LedgerEntry.client_id == mario.id))
    assert n == 1

    # Same month again is refused; an earlier month after a confirmed one too.
    with pytest.raises(distributions.DistributionError):
        distributions.create_draft(db, period=date(2026, 10, 1), profit_cents=100, note="", user_id=1)
    with pytest.raises(distributions.DistributionError):
        distributions.create_draft(db, period=date(2026, 9, 1), profit_cents=100, note="", user_id=1)
    db.rollback()

    # Month 2: 100,01 € over 1.000 IBRU -> 0,10001 €/IBRU: cents rest carried to month 3.
    d2 = distributions.create_draft(db, period=date(2026, 11, 1), profit_cents=10_001, note="", user_id=1)
    db.commit()
    distributions.confirm(db, d2.id, user_id=1)
    db.commit()
    assert d2.distributed_cents + d2.residual_cents == 10_001
    d3 = distributions.create_draft(db, period=date(2026, 12, 1), profit_cents=5_000, note="", user_id=1)
    db.commit()
    assert d3.carry_in_cents == d2.residual_cents

    # Payment: cannot exceed balance; paying zeroes it.
    bal = core.client_balance(db, mario.id)
    with pytest.raises(payouts.PayoutError):
        payouts.register(db, mario, amount_cents=bal + 1, paid_on=date(2026, 11, 20), method="BONIFICO",
                         reference="", note="", user_id=1)
    db.rollback()
    p = payouts.register(db, mario, amount_cents=bal, paid_on=date(2026, 11, 20), method="BONIFICO",
                         reference="CRO1", note="", user_id=1)
    db.commit()
    assert core.client_balance(db, mario.id) == 0
    payouts.cancel(db, p, reason="bonifico respinto", user_id=1)
    db.commit()
    assert core.client_balance(db, mario.id) == bal

    # Only the latest confirmed distribution can be cancelled; it reverses credits.
    with pytest.raises(distributions.DistributionError):
        distributions.cancel(db, d1.id, reason="x", user_id=1)
    db.rollback()
    before = core.client_balance(db, mario.id)
    m2 = next(ln.amount_cents for ln in d2.lines if ln.client_id == mario.id)
    distributions.cancel(db, d2.id, reason="utile errato", user_id=1)
    db.commit()
    assert core.client_balance(db, mario.id) == before - m2
    # The month can be redone after cancelling.
    distributions.delete_draft(db, d3, user_id=1)
    db.commit()
    distributions.create_draft(db, period=date(2026, 11, 1), profit_cents=20_000, note="", user_id=1)
    db.commit()


def test_suspended_clients_and_revocations(db):
    from app.services import clients, core, distributions

    a = _client(db, "A", 1000)  # 2
    b = _client(db, "B", 1000)  # 2
    db.commit()
    clients.adjust_units(db, a, units=-1, reason="verifica", user_id=1)
    with pytest.raises(clients.ClientError):
        clients.adjust_units(db, a, units=-5, reason="troppo", user_id=1)
    b.active = False
    db.commit()
    d = distributions.create_draft(db, period=date(2027, 1, 1), profit_cents=900, note="", user_id=1)
    db.commit()
    distributions.confirm(db, d.id, user_id=1)
    db.commit()
    assert d.total_units == 1
    assert core.client_balance(db, a.id) == 900
    assert core.client_balance(db, b.id) == 0


def test_duplicates_and_import(db):
    from app.services import clients

    _client(db, "Verdi", 2000, tax_code="VRDLGU80A01H501U")
    db.commit()
    with pytest.raises(clients.ClientError):
        _client(db, "Verdi", 2000, tax_code="vrdlgu80a01h501u")
    db.rollback()
    csv_text = ("nome;cognome;codice_fiscale;email;perdita\n"
                "Anna;Neri;NRENNA80A41H501X;anna@x.it;3.200,00\n"
                "Luigi;Verdi;VRDLGU80A01H501U;;1000\n"
                ";;;;100\n"
                "Bea;Gialli;;bea@x.it;abc\n")
    rows, problems = clients.parse_csv(db, csv_text)
    assert not problems
    status = [r.status for r in rows]
    assert status == ["ok", "duplicato", "errore", "errore"]
    assert rows[0].units == 6 and rows[0].rest_cents == 20_000
    assert clients.import_rows(db, rows, user_id=1) == 1
    db.commit()


def test_sepa_file(db):
    from xml.etree import ElementTree as ET

    from app.services import core, distributions, payouts

    c = _client(db, "Rossi", 3000, iban="IT60X0542811101000000123456")
    _client(db, "Senza", 1000)  # no IBAN: left out of the file
    core.set_setting(db, "company_name", "Test S.r.l.")
    core.set_setting(db, "company_iban", "IT60X0542811101000000123456")
    db.commit()
    d = distributions.create_draft(db, period=date(2027, 2, 1), profit_cents=80_000, note="", user_id=1)
    db.commit()
    distributions.confirm(db, d.id, user_id=1)
    db.commit()
    xml = payouts.sepa_xml(db, payouts.due_list(db), date(2027, 3, 5))
    root = ET.fromstring(xml)
    ns = {"p": "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"}
    assert root.find(".//p:GrpHdr/p:NbOfTxs", ns).text == "1"
    assert root.find(".//p:CdtTrfTxInf/p:Amt/p:InstdAmt", ns).text == "600.00"
    assert c.code in root.find(".//p:RmtInf/p:Ustrd", ns).text


def test_self_registration_then_admin_assigns(db):
    from app.services import clients, core, distributions

    prof = clients.MamifyProfile(mamify_id="m-anna", first_name="Anna", last_name="Verdi", email="Anna@Example.com",
                                 email_verified=True)
    anna, created = clients.mamify_login(db, prof)
    db.commit()
    assert created
    assert anna.code.startswith("IBR-") and anna.email == "anna@example.com" and anna.can_login
    assert core.client_units(db, anna.id) == 0
    assert db.scalars(clients.pending_query()).all() == [anna]

    # Same email from another Mamify account is refused; the same account opens the same client.
    with pytest.raises(clients.ClientError):
        clients.mamify_login(db, clients.MamifyProfile(mamify_id="m-altro", first_name="A", last_name="V",
                                                       email="ANNA@example.com", email_verified=True))
    db.rollback()
    again, created = clients.mamify_login(db, prof)
    db.commit()
    assert again.id == anna.id and not created

    # The admin assigns 4 IBRU: first assignment is an ASSEGNAZIONE, then she leaves the pending list.
    clients.adjust_units(db, anna, units=4, reason="Assegnazione iniziale", user_id=1)
    db.commit()
    assert core.client_units(db, anna.id) == 4
    assert anna.assignments[-1].kind == "ASSEGNAZIONE"
    assert db.scalars(clients.pending_query()).all() == []

    d = distributions.create_draft(db, period=date(2026, 11, 1), profit_cents=10_000, note="", user_id=1)
    db.commit()
    distributions.confirm(db, d.id, user_id=1)
    db.commit()
    assert core.client_balance(db, anna.id) == 10_000
