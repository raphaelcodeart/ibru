""""Accedi con Mamify": OAuth 2.0 authorization code with PKCE.

IBRU sends the person to Mamify's login page; Mamify sends them back to
/auth/mamify/callback with a one-time code; IBRU swaps the code for a token
(server to server, with the PKCE verifier) and reads who the person is.
No password ever passes through IBRU.
"""

import base64
import hashlib
from dataclasses import dataclass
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
    """Something went wrong with Mamify. `args[0]` is safe to show to the client;
    `step` and `detail` are the technical side, kept in the activity log for the admin."""

    def __init__(self, message: str, *, step: str = "", detail: str = ""):
        super().__init__(message)
        self.step, self.detail = step, detail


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


class HttpRefused(MamifyError):
    def __init__(self, message: str, *, step: str, status: int, body: str):
        super().__init__(message, step=step, detail=f"HTTP {status}: {body[:300]}")
        self.status, self.body = status, body


def _call(req: urllib.request.Request, what: str) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = resp.read(200_000)
    except urllib.error.HTTPError as exc:
        detail = exc.read(2000).decode("utf-8", "replace")
        log.warning("Mamify %s: HTTP %s %s", what, exc.code, detail[:300])
        raise HttpRefused("Mamify non ha confermato l'accesso: riprova", step=what, status=exc.code,
                          body=detail) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warning("Mamify %s non raggiungibile: %s", what, exc)
        raise MamifyError("Mamify al momento non risponde: riprova tra qualche minuto", step=what,
                          detail=f"non raggiungibile: {exc}") from None
    try:
        data = json.loads(body)
    except ValueError:
        log.warning("Mamify %s: risposta non JSON", what)
        raise MamifyError("Risposta inattesa da Mamify: riprova", step=what,
                          detail="risposta non JSON: " + body[:200].decode("utf-8", "replace")) from None
    if not isinstance(data, dict):
        raise MamifyError("Risposta inattesa da Mamify: riprova", step=what, detail="risposta JSON non è un oggetto")
    return data


def exchange_code(code: str, verifier: str) -> str:
    """Code -> access token. Standard OAuth wants a form; if Mamify refuses the format
    itself (not the code), the same request is sent once more as JSON."""
    fields = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
              "client_id": client_id(), "code_verifier": verifier}
    url = get_settings().mamify_token_url
    form = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(), method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        data = _call(form, "token")
    except HttpRefused as exc:
        if exc.status not in (400, 415, 422) or "invalid_grant" in exc.body:
            raise
        log.info("Mamify token: modulo rifiutato (%s), riprovo in JSON", exc.status)
        as_json = urllib.request.Request(url, data=json.dumps(fields).encode(), method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json"})
        data = _call(as_json, "token")
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        log.warning("Mamify token: nessun access_token (campi: %s)", sorted(data))
        raise MamifyError("Mamify non ha confermato l'accesso: riprova", step="token",
                          detail=f"nessun access_token; campi ricevuti: {sorted(data)}")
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
    p.fields = sorted(data)
    return p


def fetch_profile(token: str) -> MamifyProfile:
    req = urllib.request.Request(get_settings().mamify_userinfo_url, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/json"})
    return parse_profile(_call(req, "userinfo"))


# --- diagnosis for the admin -------------------------------------------------

@dataclass
class Check:
    ok: bool
    title: str
    detail: str
    whose: str        # "mamify" | "ibru" | "rete" | ""


def check_authorization() -> Check:
    """Opens Mamify's login page exactly as a client would and reads the answer.
    Writes nothing anywhere."""
    state, _verifier, challenge = new_attempt()
    req = urllib.request.Request(authorize_url(state, challenge), headers={"User-Agent": "IBRU-verifica",
                                                                          "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            status, body = resp.status, resp.read(200_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read(5000).decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return Check(False, "Mamify non raggiungibile", f"Il server di IBRU non riesce a contattare Mamify: {exc}", "rete")
    low = body.lower()
    if "non è autorizzata" in low or "non e' autorizzata" in low or "not authorized" in low:
        return Check(False, "Mamify non ha ancora autorizzato IBRU",
                     "La pagina di accesso di Mamify risponde «Questa applicazione non è autorizzata ad accedere "
                     "con Mamify». Da parte di IBRU è tutto pronto: Mamify deve autorizzare la web app con i valori "
                     "qui sotto.", "mamify")
    if 'type="password"' in low or "type='password'" in low or "type=password" in low:
        return Check(True, "Collegamento pronto",
                     "La pagina di accesso di Mamify si apre e chiede email e password: i clienti possono entrare.", "")
    text = " ".join(__import__("re").sub(r"<style.*?</style>|<script.*?</script>|<[^>]+>", " ", body,
                                         flags=__import__("re").S).split())
    return Check(False, f"Risposta inattesa da Mamify (HTTP {status})", text[:400] or "pagina vuota", "mamify")
