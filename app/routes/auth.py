import hmac
from datetime import timedelta

from fastapi import APIRouter, Depends, Form, Request
from pwdlib import PasswordHash
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.models import Client, User
from app.services import core
from app.web import (client_ip, password_login_on, current_user, flash, login_throttled, redirect, refresh_session, render,
                     session_token, start_session)

router = APIRouter()
hasher = PasswordHash.recommended()  # Argon2id
_DUMMY = hasher.hash("timing-equaliser")

MAX_FAILED = 5
LOCK_MINUTES = 15


@router.get("/login")
def login_page(request: Request):
    """Clients: only "Accedi con Mamify". Staff log in from /admin."""
    if request.session.get("uid"):
        return redirect("/")
    if request.session.get("cid"):
        return redirect("/area")
    return render(request, "login.html")


@router.get("/admin")
def staff_login_page(request: Request):
    if request.session.get("uid"):
        return redirect("/")
    return render(request, "login_staff.html")


GENERIC_ERROR = "Email o password non corretti."
LOCKED_ERROR = "Troppi tentativi su questo account: riprova tra qualche minuto."


@router.post("/login")
def login(request: Request, email: str = Form(""), password: str = Form(""), who: str = Form(""),
          db: Session = Depends(get_db)):
    """Email + password: administrators always; clients only if CLIENT_PASSWORD_LOGIN is on
    (otherwise they use Mamify)."""
    ip = client_ip(request)
    email = email.strip().lower()[:254]
    password = password[:256]          # Argon2 on megabytes of input would be a cheap DoS
    clients_too = password_login_on()
    page = "login.html" if who == "client" and clients_too else "login_staff.html"
    if login_throttled(ip):
        return render(request, page, error="Troppi tentativi. Riprova tra qualche minuto.", email=email)
    account = db.scalar(select(User).where(func.lower(User.email) == email)) if email else None
    if account is None and email and clients_too:
        account = db.scalar(select(Client).where(func.lower(Client.email) == email, Client.password_hash.is_not(None)))
    is_staff = isinstance(account, User)
    now = utcnow()
    if account is not None and account.locked_until and account.locked_until > now:
        hasher.verify(password, _DUMMY)   # same timing as a real check
        return render(request, page, error=LOCKED_ERROR, email=email)
    ok = hasher.verify(password, account.password_hash) if account is not None else (hasher.verify(password, _DUMMY) and False)
    if ok and is_staff and not account.active:
        ok = False
    if not ok:
        if account is not None:
            account.failed_logins = (account.failed_logins or 0) + 1
            if account.failed_logins >= MAX_FAILED:
                account.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                account.failed_logins = 0
            core.audit(db, account.id if is_staff else None, "accesso.fallito" if is_staff else "accesso_cliente.fallito",
                       "user" if is_staff else "client", account.id, ip=ip)
            db.commit()
        return render(request, page, error=GENERIC_ERROR, email=email)
    account.failed_logins = 0
    account.locked_until = None
    account.last_login_at = now
    core.audit(db, account.id if is_staff else None, "accesso" if is_staff else "accesso_cliente",
               "user" if is_staff else "client", account.id, ip=ip)
    db.commit()
    start_session(request, account)
    return redirect("/" if is_staff else "/area")


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    """Logs out everywhere: the account's epoch moves on, so a copied or
    forgotten cookie (another PC, a stolen one) stops working too."""
    uid, cid = request.session.get("uid"), request.session.get("cid")
    account = db.get(User, uid) if isinstance(uid, int) else db.get(Client, cid) if isinstance(cid, int) else None
    if account is not None and hmac.compare_digest(str(request.session.get("tok", "")), session_token(account)):
        account.session_epoch = (account.session_epoch or 0) + 1
        db.commit()
    request.session.clear()
    return redirect("/login")


@router.post("/password")
def change_password(request: Request, current: str = Form(""), new: str = Form(""), confirm: str = Form(""),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    if login_throttled(f"pw:u{user.id}", limit=5, window=900):
        flash(request, "Troppi tentativi: riprova tra qualche minuto", "err")
    elif not hasher.verify(current[:256], user.password_hash):
        flash(request, "La password attuale non è corretta", "err")
    elif len(new) < 10 or len(new) > 256:
        flash(request, "La nuova password deve avere almeno 10 caratteri", "err")
    elif new != confirm:
        flash(request, "Le due password non coincidono", "err")
    else:
        user.password_hash = hasher.hash(new)
        core.audit(db, user.id, "password.cambia", "user", user.id, ip=client_ip(request))
        db.commit()
        refresh_session(request, user)
        flash(request, "Password aggiornata")
    return redirect("/impostazioni")
