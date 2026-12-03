"""Accedi / Registrati con Mamify: the only way into the client area."""

import secrets
import time

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.services import clients as svc
from app.services import core, mamify
from app.web import client_ip, flash, login_throttled, redirect, safe_back, start_session

router = APIRouter()
ATTEMPT_SECONDS = 15 * 60


@router.get("/accedi-mamify")
def start(request: Request, next: str = ""):
    """Sends the person to Mamify's login page."""
    if request.session.get("uid"):
        return redirect("/")
    state, verifier, challenge = mamify.new_attempt()
    request.session["sso"] = {"state": state, "verifier": verifier, "ts": int(time.time()),
                              "next": safe_back(next, "/area")}
    return redirect(mamify.authorize_url(state, challenge))


def _back_to_login(request: Request, message: str):
    flash(request, message, "err")
    return redirect("/login")


def _log_problem(db: Session, ip: str, step: str, detail: str, shown: str) -> None:
    """Keeps the technical reason in the activity log (Impostazioni > Collegamento Mamify)."""
    db.rollback()
    core.audit(db, None, "mamify.errore", "mamify", step, ip=ip, passo=step, dettaglio=detail[:500],
               messaggio=shown)
    db.commit()


@router.get("/auth/mamify/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = "",
             db: Session = Depends(get_db)):
    attempt = request.session.pop("sso", None)
    ip = client_ip(request)
    if error:
        shown = ("Accesso con Mamify annullato." if error == "access_denied"
                 else "Mamify non ha completato l'accesso: riprova.")
        _log_problem(db, ip, "authorize", f"{error[:100]}: {error_description[:300]}", shown)
        return _back_to_login(request, shown)
    if (not isinstance(attempt, dict) or not state or not code
            or not secrets.compare_digest(str(attempt.get("state", "")), state)
            or time.time() - int(attempt.get("ts") or 0) > ATTEMPT_SECONDS):
        return _back_to_login(request, "Accesso scaduto o non valido: tocca di nuovo «Accedi con Mamify».")
    if login_throttled(f"sso:{ip}", limit=20, window=300):
        return _back_to_login(request, "Troppi tentativi. Riprova tra qualche minuto.")
    try:
        profile = mamify.fetch_profile(mamify.exchange_code(code[:2000], attempt["verifier"]))
        client, created = svc.mamify_login(db, profile, ip=ip)
        core.set_setting(db, "mamify_last_ok", utcnow().isoformat())
        if profile.fields:
            core.set_setting(db, "mamify_last_fields", ", ".join(profile.fields)[:1000])
        db.commit()
    except mamify.MamifyError as exc:
        _log_problem(db, ip, exc.step or "mamify", exc.detail, str(exc))
        return _back_to_login(request, str(exc))
    except svc.ClientError as exc:
        _log_problem(db, ip, "cliente", "accesso rifiutato da IBRU", str(exc))
        return _back_to_login(request, str(exc))
    except IntegrityError:
        db.rollback()
        return _back_to_login(request, "Accesso non riuscito per un conflitto momentaneo: riprova.")
    start_session(request, client)
    if created:
        flash(request, "Benvenuto in IBRU! Ti assegneremo le tue IBRU a breve.")
    return redirect(safe_back(str(attempt.get("next") or ""), "/area"))
