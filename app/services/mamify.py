""""Accedi con Mamify": OAuth 2.0 authorization code with PKCE.

IBRU sends the person to Mamify's login page; Mamify sends them back to
/auth/mamify/callback with a one-time code; IBRU swaps the code for a token
(server to server, with the PKCE verifier) and reads who the person is.
No password ever passes through IBRU.
"""

import base64
import hashlib
import json
import logging
import secrets
import urllib.error
import urllib.parse
import urllib.request

from app.config import get_settings
from app.services.clients import MamifyProfile

log = logging.getLogger("ibru.mamify")
TIMEOUT = 10


class MamifyError(Exception):
    """Something went wrong with Mamify: the message is safe to show."""


def redirect_uri() -> str:
    return get_settings().public_url.rstrip("/") + "/auth/mamify/callback"


def client_id() -> str:
    cfg = get_settings()
    return cfg.mamify_client_id or cfg.public_url.rstrip("/") + "/"


def new_attempt() -> tuple[str, str, str]:
    """(state, code_verifier, code_challenge) for one login attempt."""
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)          # 64 chars, within RFC 7636's 43-128
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return state, verifier, challenge


def authorize_url(state: str, challenge: str) -> str:
    query = urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id(), "redirect_uri": redirect_uri(),
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    return f"{get_settings().mamify_authorize_url}?{query}"


def _call(req: urllib.request.Request, what: str) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = resp.read(200_000)
    except urllib.error.HTTPError as exc:
        detail = exc.read(2000).decode("utf-8", "replace")
        log.warning("Mamify %s: HTTP %s %s", what, exc.code, detail[:300])
        raise MamifyError("Mamify non ha confermato l'accesso: riprova") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warning("Mamify %s non raggiungibile: %s", what, exc)
        raise MamifyError("Mamify al momento non risponde: riprova tra qualche minuto") from None
    try:
        data = json.loads(body)
    except ValueError:
        log.warning("Mamify %s: risposta non JSON", what)
        raise MamifyError("Risposta inattesa da Mamify: riprova") from None
    if not isinstance(data, dict):
        raise MamifyError("Risposta inattesa da Mamify: riprova")
    return data


def exchange_code(code: str, verifier: str) -> str:
    form = urllib.parse.urlencode({
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
        "client_id": client_id(), "code_verifier": verifier,
    }).encode()
    req = urllib.request.Request(get_settings().mamify_token_url, data=form, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    data = _call(req, "token")
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        log.warning("Mamify token: nessun access_token (campi: %s)", sorted(data))
        raise MamifyError("Mamify non ha confermato l'accesso: riprova")
    return token


def _pick(data: dict, *names: str) -> str:
    for n in names:
        v = data.get(n)
        if v not in (None, ""):
            return str(v)
    return ""


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("true", "1", "yes", "si", "sì")


def parse_profile(data: dict) -> MamifyProfile:
    for wrapper in ("user", "data", "profile"):      # tolerate {"user": {...}}
        if isinstance(data.get(wrapper), dict) and not data.get("email"):
            data = data[wrapper]
    p = MamifyProfile(
        mamify_id=_pick(data, "sub", "id", "user_id", "uid"),
        first_name=_pick(data, "given_name", "first_name", "firstname", "nome", "name"),
        last_name=_pick(data, "family_name", "last_name", "lastname", "surname", "cognome"),
        email=_pick(data, "email"),
        phone=_pick(data, "phone_number", "phone", "telefono", "mobile"),
        invite_code=_pick(data, "invite_code", "codice_invito", "referral_code", "invitation_code"),
        email_verified=_truthy(data.get("email_verified", data.get("email_confirmed", data.get("verified_email")))),
    )
    log.info("Mamify userinfo: campi ricevuti %s", sorted(data))   # names only, never the values
    return p


def fetch_profile(token: str) -> MamifyProfile:
    req = urllib.request.Request(get_settings().mamify_userinfo_url, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/json"})
    return parse_profile(_call(req, "userinfo"))
