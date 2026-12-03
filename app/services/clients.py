"""Clients, their IBRU movements and the CSV import."""

import csv
import io
import re
from dataclasses import dataclass, field

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Client, UnitAssignment, User
from app.services import core
from app.services.calc import MoneyError, format_euro, iban_is_valid, normalize_iban, parse_euro, units_from_loss


class ClientError(ValueError):
    pass


_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


FIELDS = ("first_name", "last_name", "company_name", "tax_code", "email", "phone", "iban", "tentrade_ref", "notes")
# Same limits as the database columns: a longer value is a clear message, not a crash.
MAX_LEN = {"first_name": 100, "last_name": 100, "company_name": 200, "tax_code": 32, "email": 254, "phone": 40,
           "iban": 34, "tentrade_ref": 100, "notes": 5000}
LABELS = {"first_name": "Nome", "last_name": "Cognome", "company_name": "Ragione sociale", "tax_code": "Codice fiscale",
          "email": "Email", "phone": "Telefono", "iban": "IBAN", "tentrade_ref": "Riferimento TenTrade", "notes": "Note"}
MAX_LOSS_CENTS = 100_000_000_00      # 100 milioni di euro: oltre è certamente un errore di battitura
MAX_UNITS_STEP = 1_000_000


@dataclass
class ClientInput:
    first_name: str = ""
    last_name: str = ""
    company_name: str = ""
    tax_code: str = ""
    email: str = ""
    phone: str = ""
    iban: str = ""
    tentrade_ref: str = ""
    notes: str = ""
    loss_cents: int = 0
    errors: list[str] = field(default_factory=list)

    def clean(self) -> "ClientInput":
        for f in FIELDS:
            value = "".join(ch for ch in str(getattr(self, f) or "") if ch in "\n\t" or ord(ch) >= 32).strip()
            if f != "notes":
                value = " ".join(value.split())
            setattr(self, f, value)
            if len(value) > MAX_LEN[f]:
                self.errors.append(f"{LABELS[f]}: massimo {MAX_LEN[f]} caratteri")
        self.tax_code = self.tax_code.upper()
        self.email = self.email.lower()
        self.iban = normalize_iban(self.iban)
        if not (self.last_name or self.company_name):
            self.errors.append("Serve il cognome o la ragione sociale")
        if self.iban and not iban_is_valid(self.iban):
            self.errors.append("IBAN non valido")
        if self.email and not _EMAIL.match(self.email):
            self.errors.append("Email non valida")
        if self.loss_cents < 0:
            self.errors.append("La perdita non può essere negativa")
        elif self.loss_cents > MAX_LOSS_CENTS:
            self.errors.append("Perdita troppo alta: controlla l'importo")
        return self


def find_duplicate(db: Session, data: ClientInput, exclude_id: int | None = None) -> Client | None:
    conds = []
    if data.tax_code:
        conds.append(Client.tax_code == data.tax_code)
    if data.email:
        conds.append(Client.email == data.email)
    if not conds:
        return None
    q = select(Client).where(or_(*conds))
    if exclude_id:
        q = q.where(Client.id != exclude_id)
    return db.scalar(q.limit(1))


def create(db: Session, data: ClientInput, *, grant_units: bool, user_id: int, ip: str = "") -> Client:
    data.clean()
    if data.errors:
        raise ClientError("; ".join(data.errors))
    dup = find_duplicate(db, data)
    if dup:
        raise ClientError(f"Esiste già {dup.code} {dup.display_name} con lo stesso codice fiscale o email")
    client = Client(code=core.next_client_code(db), loss_cents=data.loss_cents,
                    **{f: getattr(data, f) for f in FIELDS})
    db.add(client)
    db.flush()
    if grant_units:
        nominal = core.get_int_setting(db, "unit_nominal_cents")
        units, rest = units_from_loss(data.loss_cents, nominal)
        if units:
            reason = f"Perdita TenTrade {format_euro(data.loss_cents)} / {format_euro(nominal)}"
            if rest:
                reason += f" (resto non coperto {format_euro(rest)})"
            db.add(UnitAssignment(client_id=client.id, units=units, kind="ASSEGNAZIONE", reason=reason,
                                  created_by=user_id))
    core.audit(db, user_id, "cliente.crea", "client", client.id, ip=ip, codice=client.code,
               perdita=data.loss_cents)
    return client


def update(db: Session, client: Client, data: ClientInput, *, user_id: int, ip: str = "") -> None:
    data.clean()
    if data.errors:
        raise ClientError("; ".join(data.errors))
    dup = find_duplicate(db, data, exclude_id=client.id)
    if dup:
        raise ClientError(f"Esiste già {dup.code} {dup.display_name} con lo stesso codice fiscale o email")
    changes = {}
    for f in FIELDS:
        new = getattr(data, f)
        if getattr(client, f) != new:
            changes[f] = [getattr(client, f), new]
            setattr(client, f, new)
    if client.loss_cents != data.loss_cents:
        changes["loss_cents"] = [client.loss_cents, data.loss_cents]
        client.loss_cents = data.loss_cents
    core.audit(db, user_id, "cliente.modifica", "client", client.id, ip=ip, modifiche=changes)


def adjust_units(db: Session, client: Client, *, units: int, reason: str, user_id: int, ip: str = "") -> None:
    if units == 0:
        raise ClientError("Indica un numero di IBRU diverso da zero")
    if abs(units) > MAX_UNITS_STEP:
        raise ClientError(f"Al massimo {MAX_UNITS_STEP:,} IBRU per singola rettifica".replace(",", "."))
    if not reason.strip():
        raise ClientError("Indica il motivo")
    reason = reason.strip()[:1000]
    # Lock the client: two rettifiche at once cannot both pass the "enough IBRU" check.
    db.execute(select(Client.id).where(Client.id == client.id).with_for_update())
    current = core.client_units(db, client.id)
    if current + units < 0:
        raise ClientError(f"Il cliente ha {current} IBRU: non se ne possono togliere {abs(units)}")
    if units > 0:
        kind = "ASSEGNAZIONE" if current == 0 else "RETTIFICA"
    else:
        kind = "REVOCA"
    db.add(UnitAssignment(client_id=client.id, units=units, kind=kind, reason=reason.strip(), created_by=user_id))
    core.audit(db, user_id, "ibru.rettifica", "client", client.id, ip=ip, ibru=units, motivo=reason)


# --- self-registration with email + password (old way, off unless CLIENT_PASSWORD_LOGIN) ---

MIN_PASSWORD = 10


def register(db: Session, data: ClientInput, *, password_hash: str, ip: str = "") -> Client:
    """A person signs up from the public form. They start with 0 IBRU: an
    administrator assigns them later."""
    data.clean()
    if not data.first_name or not data.last_name:
        data.errors.append("Inserisci nome e cognome")
    if not data.email:
        data.errors.append("Inserisci l'email")
    if data.errors:
        raise ClientError("; ".join(dict.fromkeys(data.errors)))
    if db.scalar(select(User.id).where(func.lower(User.email) == data.email)):
        raise ClientError("Questa email non può essere usata per la registrazione")
    dup = find_duplicate(db, data)
    if dup and dup.can_login:
        raise ClientError("Email già registrata: accedi con le tue credenziali")
    if dup:
        raise ClientError("Risulti già tra i nostri clienti: contatta l'amministratore per attivare l'accesso")
    now = utcnow()
    client = Client(code=core.next_client_code(db), loss_cents=0, password_hash=password_hash,
                    registered_at=now, **{f: getattr(data, f) for f in FIELDS})
    db.add(client)
    db.flush()
    core.audit(db, None, "cliente.registrazione", "client", client.id, ip=ip, codice=client.code,
               email=client.email)
    return client


# --- "Accedi con Mamify" ------------------------------------------------------

@dataclass
class MamifyProfile:
    """The client as Mamify describes them after they logged in there."""
    mamify_id: str
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""
    invite_code: str = ""
    email_verified: bool = False
    fields: list[str] = field(default_factory=list)   # names Mamify sent (diagnosis only)


def mamify_login(db: Session, p: MamifyProfile, *, ip: str = "") -> tuple[Client, bool]:
    """Finds (or creates) the client of a Mamify account. Returns (client, created).

    1. Already linked: the same Mamify account always opens the same client.
    2. Not linked yet but a client with that email exists (added by an admin, imported
       from CSV): linked to it, but only if Mamify says the email is confirmed;
       otherwise anybody could open a Mamify account with someone else's email.
    3. Otherwise a new client, with 0 IBRU: an administrator assigns them later.
    """
    mid = (p.mamify_id or "").strip()[:64]
    if not mid:
        raise ClientError("Mamify non ha inviato l'identificativo dell'account")
    data = ClientInput(first_name=p.first_name, last_name=p.last_name, email=p.email, phone=p.phone)
    data.clean()
    invite = " ".join(str(p.invite_code or "").split())[:64]
    now = utcnow()

    client = db.scalar(select(Client).where(Client.mamify_id == mid))
    created = False
    if client is None:
        if not data.email or not _EMAIL.match(data.email):
            raise ClientError("Il tuo account Mamify non ha un'email valida: aggiungila su Mamify e riprova")
        if db.scalar(select(User.id).where(func.lower(User.email) == data.email)):
            raise ClientError("Questa email non può essere usata per l'area clienti")
        client = db.scalar(select(Client).where(func.lower(Client.email) == data.email).order_by(Client.id).limit(1))
        if client is not None:
            if client.mamify_id:
                raise ClientError("Questa email è già collegata a un altro account Mamify: contattaci")
            if not p.email_verified:
                raise ClientError("Risulti già tra i nostri clienti: conferma prima la tua email su Mamify, "
                                  "poi accedi di nuovo")
            client.mamify_id = mid
            client.registered_at = client.registered_at or now
            core.audit(db, None, "cliente.collegato_mamify", "client", client.id, ip=ip, email=data.email)
        else:
            if data.errors or not data.first_name or not data.last_name:
                raise ClientError("Il tuo account Mamify non ha nome e cognome: completali su Mamify e riprova")
            client = Client(code=core.next_client_code(db), loss_cents=0, mamify_id=mid, registered_at=now,
                            first_name=data.first_name, last_name=data.last_name, email=data.email,
                            phone=data.phone if len(data.phone) <= MAX_LEN["phone"] else "")
            db.add(client)
            db.flush()
            created = True
            core.audit(db, None, "cliente.registrazione", "client", client.id, ip=ip, codice=client.code,
                       email=client.email, via="mamify")
    # Fill what is still empty; what the client or the admin wrote here is never overwritten.
    for f in ("first_name", "last_name", "phone"):
        value = getattr(data, f)
        if value and not getattr(client, f) and len(value) <= MAX_LEN[f]:
            setattr(client, f, value)
    if invite:
        client.mamify_invite_code = invite
    client.mamify_email_verified = bool(p.email_verified)
    client.failed_logins, client.locked_until = 0, None
    client.last_login_at = now
    core.audit(db, None, "accesso_cliente", "client", client.id, ip=ip, via="mamify")
    return client, created


def update_own_contacts(db: Session, client: Client, *, phone: str, iban: str | None = None,
                        tax_code: str | None = None, ip: str = "") -> list[str]:
    """The client updates phone, IBAN and tax code from their profile. Returns
    the names of the changed fields. IBAN changes are always audited: it is
    where the transfers go."""
    changes = {}
    phone = " ".join(phone.split())
    if len(phone) > MAX_LEN["phone"]:
        raise ClientError("Telefono: massimo 40 caratteri")
    new = {"phone": phone}
    if iban is not None:
        iban = normalize_iban(iban)
        if iban and not iban_is_valid(iban):
            raise ClientError("IBAN non valido: controlla di averlo copiato tutto (IT + 25 caratteri)")
        new["iban"] = iban
    if tax_code is not None:
        tax_code = tax_code.strip().upper().replace(" ", "")
        if tax_code and not (len(tax_code) == 16 and tax_code.isalnum()) and not (len(tax_code) == 11 and tax_code.isdigit()):
            raise ClientError("Codice fiscale non valido (16 caratteri) o partita IVA non valida (11 cifre)")
        if tax_code and db.scalar(select(Client.id).where(Client.tax_code == tax_code, Client.id != client.id)):
            raise ClientError("Questo codice fiscale risulta già registrato: contattaci se è il tuo")
        new["tax_code"] = tax_code
    for f, value in new.items():
        if getattr(client, f) != value:
            changes[f] = [getattr(client, f), value]
            setattr(client, f, value)
    if changes:
        core.audit(db, None, "cliente.modifica_da_area", "client", client.id, ip=ip, modifiche=changes)
        if "iban" in changes:
            core.audit(db, None, "cliente.iban_cambiato", "client", client.id, ip=ip,
                       prima=changes["iban"][0], dopo=changes["iban"][1])
    return list(changes)


def pending_query():
    """Registered clients still waiting for their IBRU."""
    with_units = (select(UnitAssignment.client_id).group_by(UnitAssignment.client_id)
                  .having(func.sum(UnitAssignment.units) > 0))
    return select(Client).where(or_(Client.mamify_id.is_not(None), Client.password_hash.is_not(None)), Client.active.is_(True),
                                Client.id.not_in(with_units))


def search(db: Session, q: str):
    stmt = select(Client)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Client.code.ilike(like), Client.first_name.ilike(like), Client.last_name.ilike(like),
                              Client.company_name.ilike(like), Client.email.ilike(like), Client.tax_code.ilike(like),
                              Client.tentrade_ref.ilike(like),
                              func.concat(Client.first_name, " ", Client.last_name).ilike(like),
                              func.concat(Client.last_name, " ", Client.first_name).ilike(like)))
    return stmt.order_by(Client.last_name, Client.first_name, Client.company_name)


# --- CSV import --------------------------------------------------------------

HEADER_ALIASES = {
    "first_name": {"nome", "first_name", "firstname", "name"},
    "last_name": {"cognome", "last_name", "lastname", "surname"},
    "company_name": {"ragione_sociale", "ragione sociale", "azienda", "societa", "società", "company"},
    "tax_code": {"codice_fiscale", "codice fiscale", "cf", "partita_iva", "p.iva", "piva", "tax_code"},
    "email": {"email", "e-mail", "mail"},
    "phone": {"telefono", "cellulare", "phone", "tel"},
    "iban": {"iban"},
    "tentrade_ref": {"riferimento_tentrade", "riferimento tentrade", "id_tentrade", "id tentrade", "conto tentrade",
                     "tentrade", "account"},
    "notes": {"note", "notes"},
    "loss": {"perdita", "importo_perso", "importo perso", "perdita_tentrade", "perdita tentrade", "loss", "importo"},
}

TEMPLATE_CSV = "nome;cognome;ragione_sociale;codice_fiscale;email;telefono;iban;riferimento_tentrade;perdita;note\n" \
               "Mario;Rossi;;RSSMRA80A01H501U;mario.rossi@example.com;3331234567;IT60X0542811101000000123456;TT-1001;3.000,00;\n"


@dataclass
class ImportRow:
    line: int
    data: ClientInput
    units: int = 0
    rest_cents: int = 0
    status: str = "ok"   # ok | errore | duplicato
    message: str = ""


def _map_headers(headers: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, h in enumerate(headers):
        key = (h or "").strip().lower().replace("﻿", "")
        for field_name, aliases in HEADER_ALIASES.items():
            if key in aliases and field_name not in mapping:
                mapping[field_name] = idx
    return mapping


def parse_csv(db: Session, text: str) -> tuple[list[ImportRow], list[str]]:
    """Reads the CSV (separator ; or , auto-detected) and validates every row
    without writing anything."""
    text = text.lstrip("﻿")
    if not text.strip():
        return [], ["Il file è vuoto"]
    try:
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=";,\t")
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = ";"
    reader = csv.reader(io.StringIO(text), dialect)
    rows = list(reader)
    mapping = _map_headers(rows[0])
    problems = []
    if "loss" not in mapping:
        problems.append("Manca la colonna «perdita»")
    if "last_name" not in mapping and "company_name" not in mapping:
        problems.append("Manca la colonna «cognome» o «ragione_sociale»")
    if problems:
        return [], problems
    nominal = core.get_int_setting(db, "unit_nominal_cents")
    out: list[ImportRow] = []
    seen_keys: set[str] = set()
    for n, raw in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in raw):
            continue

        def col(name: str) -> str:
            i = mapping.get(name)
            return raw[i].strip() if i is not None and i < len(raw) else ""

        data = ClientInput(**{f: col(f) for f in FIELDS})
        row = ImportRow(line=n, data=data)
        try:
            data.loss_cents = parse_euro(col("loss"))
        except MoneyError as exc:
            data.errors.append(str(exc))
        data.clean()
        if data.errors:
            row.status, row.message = "errore", "; ".join(data.errors)
        else:
            key = data.tax_code or data.email
            dup = find_duplicate(db, data)
            if dup:
                row.status, row.message = "duplicato", f"già presente come {dup.code}"
            elif key and key in seen_keys:
                row.status, row.message = "duplicato", "ripetuto nel file"
            else:
                row.units, row.rest_cents = units_from_loss(data.loss_cents, nominal)
            if key:
                seen_keys.add(key)
        out.append(row)
    return out, []


def import_rows(db: Session, rows: list[ImportRow], *, user_id: int, ip: str = "") -> int:
    created = 0
    for row in rows:
        if row.status != "ok":
            continue
        create(db, row.data, grant_units=True, user_id=user_id, ip=ip)
        created += 1
    core.audit(db, user_id, "clienti.importa", "client", "", ip=ip, creati=created)
    return created
