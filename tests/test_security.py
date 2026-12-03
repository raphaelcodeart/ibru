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

ADMIN_PW = "adminpassword1"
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
        a.mamify_id = "m-alfa"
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


def _csrf(c, url="/admin"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).text).group(1)


def _login(c, email, pw):
    return c.post("/login", data={"csrf": _csrf(c), "email": email, "password": pw}, follow_redirects=False)


def _mamify(c, monkeypatch, profile=None, **kw):
    """Runs the whole "Accedi con Mamify" round trip with Mamify's answers faked."""
    from app.services import clients, mamify
    profile = profile or clients.MamifyProfile(**({"mamify_id": "m-alfa"} | kw))
    r = c.get("/accedi-mamify", follow_redirects=False)
    state = re.search(r"[?&]state=([^&]+)", r.headers["location"]).group(1)
    seen = {}

    def exchange(code, verifier):
        seen["verifier"] = verifier
        return "token"
    monkeypatch.setattr(mamify, "exchange_code", exchange)
    monkeypatch.setattr(mamify, "fetch_profile", lambda token: profile)
    r = c.get(f"/auth/mamify/callback?code=abc&state={state}", follow_redirects=False)
    r.seen = seen
    return r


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


def test_mamify_authorize_request_uses_pkce(env):
    import base64
    import hashlib
    from urllib.parse import parse_qs, urlparse
    c = _client()
    r = c.get("/accedi-mamify", follow_redirects=False)
    url = urlparse(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "www.mamify.app" and url.path == "/m/mamify/sso/authorize"
    assert q["response_type"] == "code" and q["code_challenge_method"] == "S256"
    assert q["redirect_uri"] == "https://ibruapp.mamify.ai/auth/mamify/callback"
    assert len(q["state"]) >= 20 and len(q["code_challenge"]) == 43


def test_mamify_registration_and_login(env, monkeypatch):
    db, a = env
    from app.models import Client
    from app.services import clients
    c = _client()
    p = clients.MamifyProfile(mamify_id="m-new", first_name="Mario", last_name="Rossi", email="Mario@Test.it",
                              phone="333 1234567", invite_code="INV42", email_verified=True)
    r = _mamify(c, monkeypatch, p)
    assert r.status_code == 303 and r.headers["location"] == "/area"
    assert len(r.seen["verifier"]) >= 43
    mario = db.scalar(select(Client).where(Client.mamify_id == "m-new"))
    assert mario.email == "mario@test.it" and mario.phone == "333 1234567" and mario.mamify_invite_code == "INV42"
    assert c.get("/area").status_code == 200
    # an admin-created client with the same (confirmed) email gets linked, not duplicated
    c2 = _client()
    a.mamify_id = None
    db.commit()
    r = _mamify(c2, monkeypatch, clients.MamifyProfile(mamify_id="m-alfa2", first_name="A", last_name="Alfa",
                                                       email="alfa@test.it", email_verified=False))
    assert r.headers["location"] == "/login"           # unconfirmed email: no takeover
    db.refresh(a)
    assert a.mamify_id is None
    r = _mamify(c2, monkeypatch, clients.MamifyProfile(mamify_id="m-alfa2", first_name="A", last_name="Alfa",
                                                       email="alfa@test.it", email_verified=True))
    assert r.headers["location"] == "/area"
    db.refresh(a)
    assert a.mamify_id == "m-alfa2" and a.last_name == "Alfa"
    assert db.scalar(select(func.count()).select_from(Client)) == 2


def test_mamify_callback_rejects_forged_or_replayed_state(env, monkeypatch):
    from app.services import mamify
    monkeypatch.setattr(mamify, "exchange_code", lambda *a: pytest.fail("must not call Mamify"))
    c = _client()
    r = c.get("/auth/mamify/callback?code=abc&state=inventato", follow_redirects=False)
    assert r.headers["location"] == "/login"
    c.get("/accedi-mamify", follow_redirects=False)
    r = c.get("/auth/mamify/callback?code=abc&state=sbagliato", follow_redirects=False)
    assert r.headers["location"] == "/login"
    assert "cid" not in str(c.cookies)  # never logged in
    r = c.get("/area", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_mamify_profile_parsing():
    from app.services.mamify import parse_profile
    p = parse_profile({"sub": 17, "given_name": "Anna", "family_name": "Verdi", "email": "a@x.it",
                       "phone_number": "+39 1", "invite_code": "ABC", "email_verified": True})
    assert (p.mamify_id, p.first_name, p.last_name, p.phone, p.invite_code, p.email_verified) == \
        ("17", "Anna", "Verdi", "+39 1", "ABC", True)
    p = parse_profile({"user": {"id": "u1", "first_name": "B", "last_name": "C", "email": "b@x.it",
                                "phone": "2", "email_confirmed": "false"}})
    assert (p.mamify_id, p.first_name, p.email_verified) == ("u1", "B", False)


def test_old_password_pages_are_gone(env):
    c = _client()
    assert c.post("/registrati", data={"first_name": "x"}).status_code in (400, 404, 405)
    assert c.post("/registrati", data={"csrf": _csrf(c), "first_name": "x"}).status_code == 404
    assert 'name="password"' not in c.get("/login").text and 'name="password"' not in c.get("/registrati").text
    assert c.post("/area/password", data={"new": "x"}).status_code in (400, 404, 405)
    assert _login(c, "alfa@test.it", "qualsiasi-password").status_code == 200   # clients cannot use /login


def test_old_email_password_login_can_be_switched_back_on(env, monkeypatch):
    """CLIENT_PASSWORD_LOGIN=true brings back registration, login and password change by email."""
    db, a = env
    from app.config import get_settings
    from app.models import Client
    monkeypatch.setattr(get_settings(), "client_password_login", True)
    c = _client()
    assert 'name="password"' in c.get("/login").text and 'name="password"' in c.get("/registrati").text
    tok = _csrf(c, "/registrati")
    base = {"csrf": tok, "first_name": "Mario", "last_name": "Rossi", "email": "mario@test.it", "phone": "333",
            "password": "password-lunga-1", "confirm": "password-lunga-1", "privacy": "1"}
    r = c.post("/registrati", data=base | {"last_name": "R" * 5000})
    assert r.status_code == 200 and "massimo 100 caratteri" in r.text
    r = c.post("/registrati", data=base | {"password": "x" * 300, "confirm": "x" * 300})
    assert "troppo lunga" in r.text
    r = c.post("/registrati", data=base, follow_redirects=False)
    assert r.headers["location"] == "/area"
    mario = db.scalar(select(Client).where(Client.email == "mario@test.it"))
    assert mario.can_login and mario.mamify_id is None
    c2 = _client()
    r = c2.post("/login", data={"csrf": _csrf(c2, "/login"), "who": "client", "email": "mario@test.it",
                                "password": "password-lunga-1"}, follow_redirects=False)
    assert r.headers["location"] == "/area"
    assert "Cambia password" in c2.get("/area/profilo").text
    # wrong password: shown on the client page, and 5 errors lock the account
    c3 = _client()
    for _ in range(5):
        r = c3.post("/login", data={"csrf": _csrf(c3, "/login"), "who": "client", "email": "mario@test.it",
                                    "password": "sbagliata"})
        assert "non corretti" in r.text
    r = c3.post("/login", data={"csrf": _csrf(c3, "/login"), "who": "client", "email": "mario@test.it",
                                "password": "password-lunga-1"})
    assert "Troppi tentativi" in r.text
    # the admin can give an email + password access to a client (also one that uses Mamify)
    c4 = _client()
    _login(c4, "admin@test.it", ADMIN_PW)
    c4.post(f"/clienti/{a.id}/password", data={"csrf": _csrf(c4, f"/clienti/{a.id}"), "new": "nuova-password-1"})
    db.refresh(a)
    assert a.password_hash and a.mamify_id == "m-alfa"
    # switched off again: the same password no longer opens anything
    monkeypatch.setattr(get_settings(), "client_password_login", False)
    c5 = _client()
    r = c5.post("/login", data={"csrf": _csrf(c5), "email": "mario@test.it", "password": "password-lunga-1"},
                follow_redirects=False)
    assert r.status_code == 200 and "non corretti" in r.text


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


def test_client_cannot_reach_staff_pages(env, monkeypatch):
    c = _client()
    assert _mamify(c, monkeypatch).headers["location"] == "/area"
    for url in ["/", "/clienti", "/pagamenti", "/movimenti", "/simulatore", "/clienti/export.xlsx", "/registro"]:
        r = c.get(url, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("/area"), url
    tok = _csrf(c, "/area/profilo")
    r = c.post("/movimenti/operazione", data={"csrf": tok, "cliente": "1", "op": "accredito", "importo": "1000",
                                              "motivo": "x"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/area")


def test_unknown_and_wrong_password_look_the_same(env):
    c = _client()
    r1 = _login(c, "nessuno@test.it", "qualcosa-di-lungo")
    r2 = _login(c, "admin@test.it", "qualcosa-di-lungo")
    assert "Email o password non corretti." in r1.text and "Email o password non corretti." in r2.text


# --- wallet ---------------------------------------------------------------------

def test_client_needs_fresh_mamify_login_to_change_iban(env, monkeypatch):
    db, a = env
    from app import web
    c = _client()
    _mamify(c, monkeypatch)
    tok = _csrf(c, "/area/profilo")
    real = web.time.time
    monkeypatch.setattr(web.time, "time", lambda: real() + 20 * 60)   # logged in 20 minutes ago
    c.get("/area/profilo")
    c.post("/area/dati", data={"csrf": tok, "phone": "1", "iban": IBAN_B})
    db.refresh(a)
    assert a.iban == IBAN_A
    assert "Conferma con Mamify" in c.get("/area/profilo").text
    monkeypatch.setattr(web.time, "time", real)
    _mamify(c, monkeypatch)                                            # confirmed again with Mamify
    tok = _csrf(c, "/area/profilo")
    c.post("/area/dati", data={"csrf": tok, "phone": "1", "iban": IBAN_B})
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


# --- Mamify readiness -----------------------------------------------------------

class _FakeResp:
    def __init__(self, body: bytes, status: int = 200):
        self.body, self.status = body, status

    def read(self, n=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_mamify_check_tells_whose_problem_it_is(monkeypatch):
    from app.services import mamify
    pages = {"no": b"<h1>Accedi con Mamify</h1><div>Questa applicazione non \xc3\xa8 autorizzata ad accedere</div>",
             "ok": b"<form><input type='email' name='email'><input type=\"password\" name='p'></form>",
             "odd": b"<p>Manutenzione</p>"}
    for key, whose, ok in [("no", "mamify", False), ("ok", "", True), ("odd", "mamify", False)]:
        monkeypatch.setattr(mamify.urllib.request, "urlopen", lambda req, timeout, b=pages[key]: _FakeResp(b))
        r = mamify.check_authorization()
        assert (r.ok, r.whose) == (ok, whose), key

    def down(req, timeout):
        raise mamify.urllib.error.URLError("timeout")
    monkeypatch.setattr(mamify.urllib.request, "urlopen", down)
    assert mamify.check_authorization().whose == "rete"


def test_token_exchange_retries_as_json_only_for_format_errors(monkeypatch):
    import io
    import json as js
    from app.services import mamify
    sent = []

    def fake(req, timeout):
        sent.append(req.get_header("Content-type"))
        if len(sent) == 1:
            raise mamify.urllib.error.HTTPError(req.full_url, 415, "x", {}, io.BytesIO(b'{"error":"unsupported"}'))
        assert js.loads(req.data)["code_verifier"] == "v" * 50
        return _FakeResp(b'{"access_token":"T"}')
    monkeypatch.setattr(mamify.urllib.request, "urlopen", fake)
    assert mamify.exchange_code("c", "v" * 50) == "T"
    assert sent == ["application/x-www-form-urlencoded", "application/json"]

    sent.clear()

    def used(req, timeout):
        sent.append(1)
        raise mamify.urllib.error.HTTPError(req.full_url, 400, "x", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
    monkeypatch.setattr(mamify.urllib.request, "urlopen", used)
    with pytest.raises(mamify.MamifyError) as exc:
        mamify.exchange_code("c", "v" * 50)
    assert len(sent) == 1 and exc.value.step == "token" and "invalid_grant" in exc.value.detail


def test_mamify_problems_are_logged_and_shown_to_admin(env, monkeypatch):
    db, a = env
    from app.models import AuditLog
    from app.services import mamify

    def refused(code, verifier):
        raise mamify.MamifyError("Mamify non ha confermato l'accesso: riprova", step="token",
                                 detail='HTTP 401: {"error":"invalid_client"}')
    c = _client()
    state = re.search(r"state=([^&]+)", c.get("/accedi-mamify", follow_redirects=False).headers["location"]).group(1)
    monkeypatch.setattr(mamify, "exchange_code", refused)
    r = c.get(f"/auth/mamify/callback?code=x&state={state}", follow_redirects=False)
    assert r.headers["location"] == "/login"
    assert "non ha confermato" in c.get("/login").text
    c.get("/auth/mamify/callback?error=unauthorized_client&error_description=app+non+in+elenco", follow_redirects=False)
    logged = db.scalars(select(AuditLog).where(AuditLog.action == "mamify.errore").order_by(AuditLog.id)).all()
    assert [e.detail["passo"] for e in logged] == ["token", "authorize"]
    # a good login records which fields Mamify sent
    from app.services import clients
    prof = clients.MamifyProfile(mamify_id="m-alfa", fields=["email", "sub"])
    assert _mamify(_client(), monkeypatch, prof).headers["location"] == "/area"

    monkeypatch.setattr(mamify, "check_authorization",
                        lambda: mamify.Check(False, "Mamify non ha ancora autorizzato IBRU", "x", "mamify"))
    adm = _client()
    _login(adm, "admin@test.it", ADMIN_PW)
    page = adm.get("/impostazioni/mamify?verifica=1").text
    assert "Mamify non ha ancora autorizzato IBRU" in page and "invalid_client" in page
    assert "https://ibruapp.mamify.ai/auth/mamify/callback" in page and "email, sub" in page
    assert "Collegamento Mamify" in adm.get("/impostazioni").text


def test_one_button_and_registrati_goes_to_login(env):
    c = _client()
    page = c.get("/login").text
    assert page.count('href="/accedi-mamify') == 1 and "Entra con Mamify" in page and "Prima volta?" in page
    r = c.get("/registrati", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
