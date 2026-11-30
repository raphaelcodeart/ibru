"""Pure IBRU calculations: no database, no clock, no I/O.

Everything that decides an amount lives here, so it can be tested exactly.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, Decimal, InvalidOperation

MONTHS_IT = [
    "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
    "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
]


# --- money -------------------------------------------------------------------

class MoneyError(ValueError):
    pass


_THOUSANDS_DOT = re.compile(r"^\d{1,3}(\.\d{3})+$")
_PLAIN_NUMBER = re.compile(r"^[0-9]{1,15}(\.[0-9]+)?$")
MAX_AMOUNT_CENTS = 1_000_000_000_00   # 1 miliardo di euro: ogni importo dell'app sta molto sotto


def parse_euro(raw: str) -> int:
    """Italian or plain euro text -> cents. "3.000" = 3000 €, "3.000,50",
    "3000,5", "3000.50", "€ 1 200" all work. Raises MoneyError."""
    s = (raw or "").strip().replace("€", "").replace("EUR", "").replace(" ", "").replace(" ", "")
    if not s:
        raise MoneyError("Importo mancante")
    negative = s.startswith("-")
    s = s.lstrip("+-")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif _THOUSANDS_DOT.match(s):
        s = s.replace(".", "")
    # Only digits and one decimal point: no "NaN", "Infinity", "1e400", "0x10".
    if not _PLAIN_NUMBER.match(s):
        raise MoneyError(f"Importo non valido: {raw[:40]}")
    try:
        value = Decimal(s)
    except InvalidOperation as exc:
        raise MoneyError(f"Importo non valido: {raw[:40]}") from exc
    if value.as_tuple().exponent < -2:  # type: ignore[operator]
        raise MoneyError("Al massimo due decimali")
    cents = int((value * 100).to_integral_value())
    if cents > MAX_AMOUNT_CENTS:
        raise MoneyError("Importo troppo alto: controlla di averlo scritto bene")
    return -cents if negative else cents


def format_euro(cents: int, *, sign: bool = False) -> str:
    """12345678 -> "123.456,78 €" (Italian format)."""
    cents = int(cents or 0)  # SQL SUM() returns Decimal
    negative = cents < 0
    whole, rest = divmod(abs(cents), 100)
    txt = f"{whole:,}".replace(",", ".") + f",{rest:02d} €"
    if negative:
        return "−" + txt
    return ("+" + txt) if sign and cents > 0 else txt


def format_unit_value(value: Decimal) -> str:
    """Euro per IBRU with up to 4 decimals, Italian format: 10 -> "10,00 €",
    3.333333 -> "3,3333 €"."""
    q = Decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
    txt = f"{q:,.4f}".replace(",", "X").replace(".", ",").replace("X", ".")
    whole, dec = txt.split(",")
    dec = dec.rstrip("0").ljust(2, "0")
    return f"{whole},{dec} €"


# --- IBRU --------------------------------------------------------------------

def units_from_loss(loss_cents: int, unit_nominal_cents: int) -> tuple[int, int]:
    """IBRU granted for a loss: one per full nominal value (rounded down).
    Returns (units, uncovered remainder in cents). 3.000 € / 500 € -> (6, 0)."""
    if unit_nominal_cents <= 0:
        raise ValueError("Valore nominale non valido")
    if loss_cents <= 0:
        return 0, 0
    return divmod(loss_cents, unit_nominal_cents)


@dataclass(frozen=True)
class Allocation:
    distributable_cents: int
    total_units: int
    unit_value: Decimal          # exact euro per IBRU (6 decimals)
    amounts: dict[int, int]      # client id -> cents
    distributed_cents: int
    residual_cents: int          # rounding rest, carried to next month


def allocate(distributable_cents: int, holdings: dict[int, int]) -> Allocation:
    """Splits the month's money proportionally to IBRU held.

    Each client gets floor(distributable * units / total_units) cents, so no
    one is ever paid a cent that does not exist; the few cents left by the
    rounding are returned as `residual_cents` and carried to the next month.
    Clients with zero or negative holdings get nothing.
    """
    if distributable_cents < 0:
        raise ValueError("Importo distribuibile negativo")
    eligible = {cid: u for cid, u in holdings.items() if u > 0}
    total = sum(eligible.values())
    if total == 0:
        return Allocation(distributable_cents, 0, Decimal(0), {}, 0, distributable_cents)
    amounts = {cid: distributable_cents * u // total for cid, u in eligible.items()}
    distributed = sum(amounts.values())
    unit_value = (Decimal(distributable_cents) / Decimal(total) / 100).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
    return Allocation(distributable_cents, total, unit_value, amounts, distributed, distributable_cents - distributed)


# --- periods -----------------------------------------------------------------

def parse_period(raw: str) -> date:
    """"2026-11" (input type=month) or "11/2026" -> date(2026, 11, 1)."""
    s = (raw or "").strip()
    m = re.match(r"^(\d{4})-(\d{1,2})$", s) or None
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
    else:
        m = re.match(r"^(\d{1,2})/(\d{4})$", s)
        if not m:
            raise ValueError("Mese non valido (usa AAAA-MM)")
        mo, y = int(m.group(1)), int(m.group(2))
    if not 1 <= mo <= 12 or not 2000 <= y <= 2100:
        raise ValueError("Mese non valido")
    return date(y, mo, 1)


def period_label(d: date) -> str:
    return f"{MONTHS_IT[d.month - 1].capitalize()} {d.year}"


# --- IBAN --------------------------------------------------------------------

def normalize_iban(raw: str) -> str:
    return re.sub(r"\s+", "", raw or "").upper()


def iban_is_valid(raw: str) -> bool:
    iban = normalize_iban(raw)
    if not re.match(r"^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$", iban):
        return False
    if iban.startswith("IT") and len(iban) != 27:
        return False
    moved = iban[4:] + iban[:4]
    digits = "".join(str(int(c, 36)) for c in moved)
    return int(digits) % 97 == 1


def format_iban(raw: str) -> str:
    iban = normalize_iban(raw)
    return " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))
