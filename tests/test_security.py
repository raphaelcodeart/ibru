"""Security: sessions, lockout, wallet races, hostile input, exports (real Postgres, *_test)."""

import io
import os
import re
from datetime import date

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL.rstrip("/").endswith("_test"), reason="TEST_DATABASE_URL (…_test) not set")

ADMIN_PW, CLIENT_PW = "adminpassword1", "clientpassword1"
IBAN_A = "IT60X0542811101000000123456"
IBAN_B = "IT07X0542811101000000654321"


@pytest.fixture()
def env(monkeypatch):
    from app import db as appdb
    from app import models  # noqa: F401
    from app import web
    from app.db import Base
    from app.models import User
    from app.routes.auth import hasher
    from app.services import clients, distributions

    engine = create_engine(URL)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(appdb, "_engine", engine)
    monkeypatch.setattr(appdb, "_SessionLocal", sessionmaker(engine, expire_on_commit=False))
    web._attempts.clear()
    with Session(engine, expire_on_commit=False) as db:
        db.add(User(id=1, email="admin@test.it", name="Admin", password_hash=hasher.hash(ADMIN_PW)))
        db.commit()
        a = clients.create(db, clients.ClientInput(last_name="Alfa", email="alfa@test.it", loss_cents=500_000,
                                                   iban=IBAN_A), grant_units=True, user_id=1)
        a.password_hash = hasher.hash(CLIENT_PW)
        db.commit()
        d = distributions.create_draft(db, period=date(2026, 9, 1), profit_cents=100_000, note="", user_id=1)
        db.commit()
        distributions.confirm(db, d.id, user_id=1)
        db.commit()
        yield db, a
    web._attempts.clear()
    engine.dispose()


def _client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app, base_url="https://testserver")


def _csrf(c, url="/login"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).text).group(1)


def _login(c, email, pw):
    return c.post("/login", data={"csrf": _csrf(c), "email": email, "password": pw}, follow_redirects=False)


# --- input that used to crash or leak framework details ----------------------

def test_bad_query_params_give_a_page_not_json(env):
    c = _client()
    assert _login(c, "admin@test.it", ADMIN_PW).headers["location"] == "/"
    for url in ["/simulatore?importo=25000%2C00&attesa=", "/simulatore?importo=1,00&attesa=abc",
                "/simulatore?importo=NaN", "/simulatore?importo=1e400", "/simulatore?importo=99999999999999",
                "/clienti?page=abc", "/clienti?page=99999999999999999999", "/registro?page=-5",
                "/movimenti?cliente=abc", "/movimenti?cliente=99999999999999999999", "/movimenti?dal=x&al=2026-99-99"]:
        r = c.get(url)
        assert r.status_code == 200, (url, r.status_code, r.text[:300])
        assert '"detail"' not in r.text
    r = c.get("/distribuzioni/abc")
    assert r.status_code == 400 and "text/html" in r.headers["content-type"]
    r = c.get("/non-esiste")
    assert r.status_code == 404 and "Pagina non trovata" in r.text


def test_money_parser_rejects_tricks():
    from app.services.calc import MoneyError, parse_euro
    for raw in ["NaN", "Infinity", "-Infinity", "1e5", "0x10", "1_000", "١٢٣", "1.000.000.000.000,00", "12,345"]:
        with pytest.raises(MoneyError):
            parse_euro(raw)


def test_long_and_hostile_registration_is_refused_cleanly(env):
    c = _client()
    tok = _csrf(c, "/registrati")
    base = {"csrf": tok, "first_name": "Mario", "last_name": "Rossi", "email": "mario@test.it", "phone": "333",
            "password": "password-lunga-1", "confirm": "password-lunga-1", "privacy": "1"}
    r = c.post("/registrati", data=base | {"last_name": "R" * 5000})
    assert r.status_code == 200 and "massimo 100 caratteri" in r.text
    r = c.post("/registrati", data=base | {"email": "non-una-email"})
    assert r.status_code == 200 and "Email non valida" in r.text
    r = c.post("/registrati", data=base | {"password": "x" * 300, "confirm": "x" * 300})
    assert "troppo lunga" in r.text


def test_csrf_is_required(env):
    c = _client()
    r = c.post("/login", data={"email": "admin@test.it", "password": ADMIN_PW}, follow_redirects=False)
    assert r.status_code == 400


# --- sessions -----------------------------------------------------------------

def test_logout_kills_copied_cookies(env):
    c = _client()
    _login(c, "admin@test.it", ADMIN_PW)
    stolen = dict(c.cookies)
    assert c.get("/clienti", follow_redirects=False).status_code == 200
    c.post("/logout", data={"csrf": _csrf(c, "/impostazioni")}, follow_redirects=False)
    thief = _client()
    thief.cookies.update(stolen)
    r = thief.get("/clienti", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/login")


def test_cookie_does_not_contain_password_hash(env):
    import base64
    import json
    db, a = env
    from app.models import User
    c = _client()
    _login(c, "admin@test.it", ADMIN_PW)
    payload = json.loads(base64.b64decode(c.cookies["ibru_session"].split(".")[0] + "=="))
    h = db.get(User, 1).password_hash
    assert not any(str(v) in h for v in payload.values() if isinstance(v, str) and len(v) > 6)


def test_idle_session_expires(env, monkeypatch):
    from app import web
    c = _client()
    _login(c, "admin@test.it", ADMIN_PW)
    real = web.time.time
    monkeypatch.setattr(web.time, "time", lambda: real() + 2 * 3600)
    r = c.get("/clienti", follow_redirects=False)
    assert r.status_code == 303


def test_client_cannot_reach_staff_pages(env):
    c = _client()
    assert _login(c, "alfa@test.it", CLIENT_PW).headers["location"] == "/area"
    for url in ["/", "/clienti", "/pagamenti", "/movimenti", "/simulatore", "/clienti/export.xlsx", "/registro"]:
        r = c.get(url, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("/area"), url
    tok = _csrf(c, "/area/profilo")
    r = c.post("/movimenti/operazione", data={"csrf": tok, "cliente": "1", "op": "accredito", "importo": "1000",
                                              "motivo": "x"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/area")


def test_client_account_lockout(env):
    db, a = env
    c = _client()
    for _ in range(5):
        assert "non corretti" in _login(c, "alfa@test.it", "sbagliata").text
    r = _login(c, "alfa@test.it", CLIENT_PW)          # right password, but locked now
    assert r.status_code == 200 and "Troppi tentativi" in r.text
    db.refresh(a)
    assert a.locked_until is not None


def test_unknown_and_wrong_password_look_the_same(env):
    c = _client()
    r1 = _login(c, "nessuno@test.it", "qualcosa-di-lungo")
    r2 = _login(c, "admin@test.it", "qualcosa-di-lungo")
    assert "Email o password non corretti." in r1.text and "Email o password non corretti." in r2.text


# --- wallet ---------------------------------------------------------------------

def test_client_needs_password_to_change_iban(env):
    db, a = env
    c = _client()
    _login(c, "alfa@test.it", CLIENT_PW)
    tok = _csrf(c, "/area/profilo")
    c.post("/area/dati", data={"csrf": tok, "phone": "1", "iban": IBAN_B, "current": ""})
    db.refresh(a)
    assert a.iban == IBAN_A
    c.post("/area/dati", data={"csrf": tok, "phone": "1", "iban": IBAN_B, "current": CLIENT_PW})
    db.refresh(a)
    assert a.iban == IBAN_B
    # the change is flagged on the payments page
    from app.services import payouts
    assert any(d.iban_changed_at for d in payouts.due_list(db) if d.client.id == a.id) or \
        payouts.recent_iban_changes(db).get(a.id)


def test_payout_cannot_be_cancelled_twice(env):
    db, a = env
    from app.models import LedgerEntry
    from app.services import core, payouts
    before = core.client_balance(db, a.id)
    p = payouts.register(db, a, amount_cents=10_000, paid_on=date.today(), method="BONIFICO", reference="",
                         note="", user_id=1)
    db.commit()
    payouts.cancel(db, p, reason="errore", user_id=1)
    db.commit()
    with pytest.raises(payouts.PayoutError):
        payouts.cancel(db, p, reason="di nuovo", user_id=1)
    db.rollback()
    assert core.client_balance(db, a.id) == before
    assert db.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.payout_id == p.id,
                                                                          LedgerEntry.kind == "STORNO")) == 1


def test_wallet_never_goes_negative_by_hand(env):
    db, a = env
    from app.services import core, payouts, wallet
    bal = core.client_balance(db, a.id)
    with pytest.raises(wallet.WalletError):
        wallet.manual(db, a, op="storno", amount_cents=bal + 1, reason="x", user_id=1)
    db.rollback()
    with pytest.raises(payouts.PayoutError):
        payouts.register(db, a, amount_cents=bal + 1, paid_on=date.today(), method="BONIFICO", reference="",
                         note="", user_id=1)
    db.rollback()
    with pytest.raises(payouts.PayoutError):   # implausible date
        payouts.register(db, a, amount_cents=1, paid_on=date(1999, 1, 1), method="BONIFICO", reference="",
                         note="", user_id=1)
    db.rollback()
    assert core.client_balance(db, a.id) == bal


def test_ibru_adjustment_bounds(env):
    db, a = env
    from app.services import clients
    with pytest.raises(clients.ClientError):
        clients.adjust_units(db, a, units=10**9, reason="x", user_id=1)
    with pytest.raises(clients.ClientError):
        clients.adjust_units(db, a, units=-10**6, reason="x", user_id=1)


def test_open_redirect_blocked(env):
    from app.web import safe_back
    assert safe_back("/clienti/3#x", "/m") == "/clienti/3#x"
    for bad in ["//evil.com", "/\\evil.com", "https://evil.com", "javascript:alert(1)", "/\x00x", ""]:
        assert safe_back(bad, "/m") == "/m"
    c = _client()
    _login(c, "admin@test.it", ADMIN_PW)
    tok = _csrf(c, "/movimenti")
    r = c.post("/movimenti/operazione", data={"csrf": tok, "cliente": "1", "op": "accredito", "importo": "1",
                                              "motivo": "x", "back": "/\\evil.com"}, follow_redirects=False)
    assert r.headers["location"] == "/movimenti"


# --- exports --------------------------------------------------------------------

def test_exports_neutralise_formulas(env):
    db, a = env
    from openpyxl import load_workbook
    a.last_name = '=HYPERLINK("http://evil","clic")'
    db.commit()
    c = _client()
    _login(c, "admin@test.it", ADMIN_PW)
    csv_text = c.get("/clienti/export.csv").text
    assert "'=HYPERLINK" in csv_text and ";=HYPERLINK" not in csv_text
    wb = load_workbook(io.BytesIO(c.get("/clienti/export.xlsx").content))
    values = [cell.value for row in wb.active.iter_rows() for cell in row if isinstance(cell.value, str)]
    assert not any(v.startswith("=") for v in values)
    assert any(v.startswith("'=HYPERLINK") for v in values)
