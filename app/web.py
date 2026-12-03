"""Shared web helpers: templates, current user, CSRF, flash messages."""

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Client, User
from app.services.calc import format_euro, format_iban, format_unit_value, period_label

TZ = ZoneInfo(get_settings().timezone)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def _dt(value: datetime | None) -> str:
    return value.astimezone(TZ).strftime("%d/%m/%Y %H:%M") if value else ""


def _d(value) -> str:
    return value.strftime("%d/%m/%Y") if value else ""


_DAYS = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
_MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
           "novembre", "dicembre"]


def _day(value: datetime | None) -> str:
    """Day header for transaction lists: "Oggi", "Ieri", "Sabato 22 novembre 2026"."""
    if not value:
        return ""
    d = value.astimezone(TZ).date()
    today = datetime.now(TZ).date()
    if d == today:
        return "Oggi"
    if (today - d).days == 1:
        return "Ieri"
    return f"{_DAYS[d.weekday()].capitalize()} {d.day} {_MONTHS[d.month - 1]} {d.year}"


def _hm(value: datetime | None) -> str:
    return value.astimezone(TZ).strftime("%H:%M") if value else ""


def _int(value: int) -> str:
    return f"{int(value or 0):,}".replace(",", ".")


templates.env.filters.update(euro=format_euro, unitv=format_unit_value, iban=format_iban, period=period_label,
                             dt=_dt, d=_d, num=_int, day=_day, hm=_hm)
templates.env.globals["app_name"] = get_settings().app_name


def password_login_on() -> bool:
    """The old email + password login for clients (kept, off by default: CLIENT_PASSWORD_LOGIN)."""
    return bool(get_settings().client_password_login)


templates.env.globals["password_login_on"] = password_login_on


class Page:
    """In-memory pagination for any list, with links that keep the other query
    parameters (filters, other lists' pages) and jump back to `anchor`."""

    def __init__(self, request: Request, items, *, param: str = "page", per: int = 25, anchor: str = ""):
        items = list(items)
        self.request, self.param, self.per, self.anchor = request, param, per, anchor
        self.total = len(items)
        self.pages = max(1, -(-self.total // per))
        try:
            n = int(request.query_params.get(param, 1))
        except (TypeError, ValueError):
            n = 1
        self.page = min(max(1, n), self.pages)
        start = (self.page - 1) * per
        self.items = items[start:start + per]
        self.first = start + 1 if self.total else 0
        self.last = start + len(self.items)

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return len(self.items)

    def __bool__(self):
        return self.total > 0

    def url(self, n: int) -> str:
        from urllib.parse import urlencode
        params = dict(self.request.query_params)
        params[self.param] = str(n)
        return "?" + urlencode(params) + (f"#{self.anchor}" if self.anchor else "")

    def window(self) -> list[int | None]:
        """1 … 4 5 [6] 7 8 … 20  (None = ellipsis)."""
        shown = {1, self.pages, *range(self.page - 2, self.page + 3)}
        out, prev = [], 0
        for n in sorted(x for x in shown if 1 <= x <= self.pages):
            if n - prev > 1:
                out.append(None)
            out.append(n)
            prev = n
        return out


class NotAuthenticated(Exception):
    pass


def client_ip(request: Request) -> str:
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "")


def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        request.session["csrf"] = tok
    return tok


async def check_csrf(request: Request) -> None:
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        form = await request.form()
        sent = form.get("csrf") or request.headers.get("x-csrf-token")
        if not sent or not secrets.compare_digest(str(sent), request.session.get("csrf", "")):
            raise HTTPException(400, "Sessione scaduta: ricarica la pagina e riprova")


# --- sessions ------------------------------------------------------------------
# The session lives in a signed cookie. What ties it to the account is a token
# derived (HMAC) from the password hash and a per-account epoch: changing the
# password or logging out (epoch + 1) makes every older cookie useless. Nothing
# of the password hash itself ends up in the cookie.

IDLE_SECONDS = {"uid": 60 * 60, "cid": 2 * 60 * 60}   # staff 1 h, clients 2 h of inactivity


def session_token(account) -> str:
    key = get_settings().session_secret.encode()
    link = account.password_hash if isinstance(account, User) else f"{account.mamify_id}|{account.password_hash}"
    msg = f"{type(account).__name__}|{account.id}|{link}|{account.session_epoch or 0}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()[:32]


def start_session(request: Request, account) -> None:
    """Fresh session after a login (no fixation: the old content is dropped)."""
    request.session.clear()
    kind = "uid" if isinstance(account, User) else "cid"
    request.session[kind] = account.id
    request.session["tok"] = session_token(account)
    request.session["seen"] = int(time.time())
    request.session["at"] = int(time.time())     # when the person really logged in


def recently_logged_in(request: Request, seconds: int = 15 * 60) -> bool:
    return int(time.time()) - int(request.session.get("at") or 0) <= seconds


def refresh_session(request: Request, account) -> None:
    """After a password change: keep this session, drop all the others."""
    request.session["tok"] = session_token(account)


def _check_session(request: Request, kind: str, account) -> bool:
    if not account or not (account.password_hash if isinstance(account, User) else account.can_login):
        return False
    if not hmac.compare_digest(str(request.session.get("tok", "")), session_token(account)):
        return False
    now = int(time.time())
    seen = int(request.session.get("seen") or 0)
    if now - seen > IDLE_SECONDS[kind]:
        return False
    if now - seen > 60:          # avoid rewriting the cookie on every click
        request.session["seen"] = now
    return True


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    uid = request.session.get("uid")
    if not uid and request.session.get("cid"):
        raise NotAuthenticated("/area")  # a client on a staff page: back to their area
    user = db.get(User, uid) if isinstance(uid, int) else None
    if not user or not user.active or not _check_session(request, "uid", user):
        request.session.clear()
        raise NotAuthenticated()
    return user


def current_client(request: Request, db: Session = Depends(get_db)) -> Client:
    cid = request.session.get("cid")
    client = db.get(Client, cid) if isinstance(cid, int) else None
    if not client or not _check_session(request, "cid", client):
        request.session.clear()
        raise NotAuthenticated()
    return client


def safe_back(url: str, default: str) -> str:
    """Only same-site paths: "/clienti/3" yes; "//evil", "/\\evil", "https://…" no."""
    url = (url or "").strip()
    if url.startswith("/") and not url.startswith("//") and "\\" not in url and not any(ord(ch) < 32 for ch in url):
        return url
    return default


_NUMBER_TEXT = __import__("re").compile(r"^-?[\d.,]+$")


def sheet_text(value):
    """Text that a spreadsheet must show as text, never run as a formula
    (CSV/Excel injection: a name like "=HYPERLINK(...)" typed at registration).
    Plain numbers such as "-12,50" are left alone."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") and not _NUMBER_TEXT.match(value):
        return "'" + value
    return value


class SafeCsv:
    """csv.writer that neutralises formulas in every cell."""

    def __init__(self, buf, **kw):
        import csv
        self._w = csv.writer(buf, **kw)

    def writerow(self, row):
        self._w.writerow([sheet_text(v) for v in row])


def admin_user(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Operazione riservata agli amministratori")
    return user


def flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session.setdefault("flash", []).append([kind, message])


def nav_counts() -> dict:
    """Badges of the admin sidebar (a few cheap counts)."""
    from sqlalchemy import func, select

    from app.db import SessionLocal
    from app.models import Distribution
    from app.services import core
    from app.services.clients import pending_query
    with SessionLocal() as db:
        threshold = core.get_int_setting(db, "min_payout_cents")
        return {
            "pending": db.scalar(select(func.count()).select_from(pending_query().subquery())) or 0,
            "drafts": db.scalar(select(func.count()).select_from(Distribution).where(Distribution.status == "BOZZA")) or 0,
            "due": sum(1 for b in core.all_balances(db).values() if b >= threshold),
        }


def render(request: Request, template: str, user: User | None = None, **ctx):
    messages = request.session.pop("flash", [])
    return templates.TemplateResponse(request, template, {
        "user": user, "csrf": csrf_token(request), "messages": messages, "path": request.url.path,
        "nav": nav_counts() if user else {}, **ctx,
    })


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


# --- login throttling (single process: in-memory is enough) ------------------

_attempts: dict[str, deque] = defaultdict(deque)
_last_prune = 0.0


def _prune(now: float) -> None:
    """Drop keys with no recent attempt, so the table cannot grow forever."""
    global _last_prune
    if now - _last_prune < 600:
        return
    _last_prune = now
    for key in [k for k, q in _attempts.items() if not q or now - q[-1] > 3600]:
        del _attempts[key]


def login_throttled(ip: str, limit: int = 10, window: int = 300) -> bool:
    now = time.monotonic()
    _prune(now)
    q = _attempts[ip]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        return True
    q.append(now)
    return False
