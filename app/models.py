"""IBRU tables.

Money is always integer euro cents. Nothing that moves money is ever updated
in place or deleted: IBRU holdings are the sum of `unit_assignments`, a
client's balance is the sum of `ledger_entries`, and corrections are new rows
(rettifica / storno) that point at what they correct.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, utcnow


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    # admin: everything; viewer: read only.
    role: Mapped[str] = mapped_column(String(16), default="admin")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    # Bumped on logout: every session cookie issued before stops working.
    session_epoch: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (CheckConstraint("role IN ('admin','viewer')", name="role"),)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)  # IBR-00001
    first_name: Mapped[str] = mapped_column(String(100), default="")
    last_name: Mapped[str] = mapped_column(String(100), default="")
    company_name: Mapped[str] = mapped_column(String(200), default="")
    tax_code: Mapped[str] = mapped_column(String(32), default="")
    email: Mapped[str] = mapped_column(String(254), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    iban: Mapped[str] = mapped_column(String(34), default="")
    # What the client lost on TenTrade, the basis for the initial IBRU.
    loss_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    tentrade_ref: Mapped[str] = mapped_column(String(100), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Set when the client registered from the public page (they can log in to /area).
    password_hash: Mapped[str | None] = mapped_column(String(255))
    registered_at: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None]
    session_epoch: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # "Accedi con Mamify": the Mamify account this client logs in with (the only way in).
    mamify_id: Mapped[str | None] = mapped_column(String(64))
    mamify_invite_code: Mapped[str] = mapped_column(String(64), default="", server_default="")
    mamify_email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    assignments: Mapped[list["UnitAssignment"]] = relationship(back_populates="client", order_by="UnitAssignment.id")

    __table_args__ = (
        CheckConstraint("loss_cents >= 0", name="loss_non_negative"),
        Index("ix_clients_tax_code", "tax_code"),
        Index("ix_clients_email", "email"),
        # One login per email.
        Index("uq_clients_login_email", text("lower(email)"), unique=True,
              postgresql_where=text("password_hash IS NOT NULL")),
        Index("uq_clients_mamify_id", "mamify_id", unique=True, postgresql_where=text("mamify_id IS NOT NULL")),
    )

    @property
    def can_login(self) -> bool:
        return bool(self.mamify_id or self.password_hash)

    @property
    def display_name(self) -> str:
        person = f"{self.last_name} {self.first_name}".strip()
        if self.company_name and person:
            return f"{self.company_name} ({person})"
        return self.company_name or person or self.code


class UnitAssignment(Base):
    """One movement of IBRU for a client. Holdings = SUM(units)."""

    __tablename__ = "unit_assignments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="RESTRICT"), index=True)
    units: Mapped[int] = mapped_column(Integer)  # negative for a revoca/rettifica in meno
    # ASSEGNAZIONE (from the loss), RETTIFICA (manual +/-), REVOCA (negative)
    kind: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    client: Mapped[Client] = relationship(back_populates="assignments")

    __table_args__ = (
        CheckConstraint("units <> 0", name="units_non_zero"),
        CheckConstraint("kind IN ('ASSEGNAZIONE','RETTIFICA','REVOCA')", name="kind"),
    )


class Distribution(Base):
    """A monthly profit distribution.

    BOZZA: preview, recomputed live, editable, deletable.
    CONFERMATA: frozen; lines and ledger credits written.
    ANNULLATA: credits reversed with STORNO entries; kept for history.
    """

    __tablename__ = "distributions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period: Mapped[date] = mapped_column(Date)  # first day of the month
    profit_cents: Mapped[int] = mapped_column(BigInteger)
    carry_in_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # rounding rest from the previous month
    distributable_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    total_units: Mapped[int] = mapped_column(Integer, default=0)
    unit_value: Mapped[Decimal] = mapped_column(Numeric(20, 6), default=0)  # euro per IBRU, exact
    distributed_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    residual_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # carried to the next month
    status: Mapped[str] = mapped_column(String(16), default="BOZZA")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None]
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancelled_at: Mapped[datetime | None]
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancel_reason: Mapped[str] = mapped_column(Text, default="")

    lines: Mapped[list["DistributionLine"]] = relationship(back_populates="distribution", order_by="DistributionLine.id")

    __table_args__ = (
        CheckConstraint("profit_cents > 0", name="profit_positive"),
        CheckConstraint("status IN ('BOZZA','CONFERMATA','ANNULLATA')", name="status"),
        # One live distribution per month (cancelled ones do not count).
        Index("uq_distributions_period_live", "period", unique=True, postgresql_where=text("status <> 'ANNULLATA'")),
    )


class DistributionLine(Base):
    __tablename__ = "distribution_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    distribution_id: Mapped[int] = mapped_column(ForeignKey("distributions.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="RESTRICT"), index=True)
    units: Mapped[int] = mapped_column(Integer)
    amount_cents: Mapped[int] = mapped_column(BigInteger)

    distribution: Mapped[Distribution] = relationship(back_populates="lines")
    client: Mapped[Client] = relationship()

    __table_args__ = (UniqueConstraint("distribution_id", "client_id", name="uq_distribution_lines_dist_client"),)


class Payout(Base):
    """Money actually sent to a client (bonifico)."""

    __tablename__ = "payouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="RESTRICT"), index=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    paid_on: Mapped[date] = mapped_column(Date)
    method: Mapped[str] = mapped_column(String(16), default="BONIFICO")
    reference: Mapped[str] = mapped_column(String(140), default="")  # CRO / TRN / riferimento distinta
    iban: Mapped[str] = mapped_column(String(34), default="")  # IBAN used, frozen at payment time
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="ESEGUITO")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancelled_at: Mapped[datetime | None]
    cancel_reason: Mapped[str] = mapped_column(Text, default="")

    client: Mapped[Client] = relationship()

    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="amount_positive"),
        CheckConstraint("status IN ('ESEGUITO','ANNULLATO')", name="status"),
        CheckConstraint("method IN ('BONIFICO','ALTRO')", name="method"),
    )


class LedgerEntry(Base):
    """A client's account. Balance = SUM(amount_cents)."""

    __tablename__ = "ledger_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="RESTRICT"), index=True)
    # ACCREDITO (+, distribution), PAGAMENTO (-, payout), STORNO (reversal), RETTIFICA (manual +/-)
    kind: Mapped[str] = mapped_column(String(16))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    distribution_id: Mapped[int | None] = mapped_column(ForeignKey("distributions.id"), index=True)
    payout_id: Mapped[int | None] = mapped_column(ForeignKey("payouts.id"), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    __table_args__ = (
        CheckConstraint("amount_cents <> 0", name="amount_non_zero"),
        CheckConstraint("kind IN ('ACCREDITO','PAGAMENTO','STORNO','RETTIFICA')", name="kind"),
        # A distribution credits a client once; a payout is debited once.
        Index("uq_ledger_credit_once", "distribution_id", "client_id", unique=True,
              postgresql_where=text("kind = 'ACCREDITO'")),
        Index("uq_ledger_payout_once", "payout_id", unique=True, postgresql_where=text("kind = 'PAGAMENTO'")),
    )


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(32), default="")
    entity_id: Mapped[str] = mapped_column(String(64), default="")
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)

    user: Mapped[User | None] = relationship()
