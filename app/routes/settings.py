import secrets

from fastapi import APIRouter, Depends, Form, Request
from pwdlib import PasswordHash
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AuditLog, Distribution, User
from app.services import core
from app.services.calc import MoneyError, iban_is_valid, normalize_iban, parse_euro
from app.web import admin_user, client_ip, current_user, flash, redirect, render

router = APIRouter()
hasher = PasswordHash.recommended()


@router.get("/impostazioni")
def page(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    values = {k: core.get_setting(db, k) for k in core.DEFAULT_SETTINGS}
    users = db.scalars(select(User).order_by(User.name)).all()
    locked_nominal = bool(db.scalar(select(func.count()).select_from(Distribution)
                                    .where(Distribution.status == "CONFERMATA")))
    return render(request, "impostazioni/index.html", user, values=values, users=users, locked_nominal=locked_nominal)


@router.post("/impostazioni")
def save(request: Request, unit_nominal: str = Form(""), min_payout: str = Form(""), company_name: str = Form(""),
         company_iban: str = Form(""), company_bic: str = Form(""), payment_reason: str = Form(""),
         user: User = Depends(admin_user), db: Session = Depends(get_db)):
    try:
        nominal = parse_euro(unit_nominal)
        threshold = parse_euro(min_payout or "0")
    except MoneyError as exc:
        flash(request, str(exc), "err")
        return redirect("/impostazioni")
    iban = normalize_iban(company_iban)
    if nominal <= 0:
        flash(request, "Il valore nominale deve essere maggiore di zero", "err")
        return redirect("/impostazioni")
    if iban and not iban_is_valid(iban):
        flash(request, "IBAN aziendale non valido", "err")
        return redirect("/impostazioni")
    before = {k: core.get_setting(db, k) for k in core.DEFAULT_SETTINGS}
    new = {"unit_nominal_cents": str(nominal), "min_payout_cents": str(max(0, threshold)),
           "company_name": company_name.strip()[:70], "company_iban": iban, "company_bic": company_bic.strip().upper()[:11],
           "payment_reason": payment_reason.strip()[:100]}
    for k, v in new.items():
        core.set_setting(db, k, v)
    core.audit(db, user.id, "impostazioni.salva", "settings", "", ip=client_ip(request),
               modifiche={k: [before[k], v] for k, v in new.items() if before[k] != v})
    db.commit()
    flash(request, "Impostazioni salvate")
    return redirect("/impostazioni")


@router.post("/utenti")
def add_user(request: Request, name: str = Form(""), email: str = Form(""), role: str = Form("viewer"),
             user: User = Depends(admin_user), db: Session = Depends(get_db)):
    email, name = email.strip().lower(), name.strip()
    if not name or "@" not in email or len(email) > 254 or len(name) > 120:
        flash(request, "Nome ed email sono obbligatori", "err")
        return redirect("/impostazioni")
    if db.scalar(select(User).where(func.lower(User.email) == email)):
        flash(request, "Esiste già un utente con questa email", "err")
        return redirect("/impostazioni")
    password = secrets.token_urlsafe(12)
    new = User(name=name.strip(), email=email, role="admin" if role == "admin" else "viewer",
               password_hash=hasher.hash(password))
    db.add(new)
    db.flush()
    core.audit(db, user.id, "utente.crea", "user", new.id, ip=client_ip(request), email=email, ruolo=new.role)
    db.commit()
    flash(request, f"Utente creato. Password provvisoria (mostrata solo ora): {password}", "warn")
    return redirect("/impostazioni")


@router.post("/utenti/{user_id}/stato")
def toggle_user(user_id: int, request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target or target.id == user.id:
        flash(request, "Non puoi disattivare te stesso", "err")
        return redirect("/impostazioni")
    target.active = not target.active
    core.audit(db, user.id, "utente.attiva" if target.active else "utente.disattiva", "user", target.id,
               ip=client_ip(request))
    db.commit()
    flash(request, "Utente aggiornato")
    return redirect("/impostazioni")


@router.post("/utenti/{user_id}/reset")
def reset_user(user_id: int, request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target:
        return redirect("/impostazioni")
    password = secrets.token_urlsafe(12)
    target.password_hash = hasher.hash(password)
    target.failed_logins = 0
    target.locked_until = None
    core.audit(db, user.id, "utente.reset_password", "user", target.id, ip=client_ip(request))
    db.commit()
    flash(request, f"Nuova password provvisoria per {target.email} (mostrata solo ora): {password}", "warn")
    return redirect("/impostazioni")


@router.get("/registro")
def audit_log(request: Request, page: str = "1", user: User = Depends(current_user), db: Session = Depends(get_db)):
    page = min(max(1, int(page) if page.isdigit() and len(page) < 7 else 1), 100_000)
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).offset((page - 1) * 100).limit(101)).all()
    return render(request, "impostazioni/audit.html", user, rows=rows[:100], page=page, more=len(rows) > 100)


@router.get("/impostazioni/mamify")
def mamify_page(request: Request, verifica: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    """State of "Accedi con Mamify": what to give Mamify, a live check, recent problems."""
    from datetime import datetime

    from app.config import get_settings
    from app.services import mamify
    from app.web import password_login_on
    cfg = get_settings()
    check = mamify.check_authorization() if verifica else None
    events = db.scalars(select(AuditLog).where(AuditLog.action.in_(("mamify.errore",)))
                        .order_by(AuditLog.id.desc()).limit(15)).all()
    logins = db.scalars(select(AuditLog).where(AuditLog.action.in_(("accesso_cliente", "cliente.registrazione",
                                                                     "cliente.collegato_mamify")))
                        .order_by(AuditLog.id.desc()).limit(200)).all()
    logins = [e for e in logins if (e.detail or {}).get("via") == "mamify" or e.action == "cliente.collegato_mamify"][:10]
    last_ok = core.get_setting(db, "mamify_last_ok")
    from app.models import Client
    return render(request, "impostazioni/mamify.html", user, check=check, events=events, logins=logins,
                  web_app=cfg.public_url.rstrip("/") + "/", client_id=mamify.client_id(),
                  redirect_uri=mamify.redirect_uri(), authorize_url=cfg.mamify_authorize_url,
                  token_url=cfg.mamify_token_url, userinfo_url=cfg.mamify_userinfo_url,
                  last_ok=datetime.fromisoformat(last_ok) if last_ok else None,
                  last_fields=core.get_setting(db, "mamify_last_fields"),
                  linked=db.scalar(select(func.count()).select_from(Client).where(Client.mamify_id.is_not(None))) or 0,
                  password_login=password_login_on())
