"""Command line: python -m app.cli create-admin --email x --name "Y"
              python -m app.cli reset-password --email x

Prints a generated password once; it is never stored in clear."""

import argparse
import secrets
import sys

from pwdlib import PasswordHash
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import User
from app.services import core


def create_admin(email: str, name: str) -> None:
    email = email.strip().lower()
    with SessionLocal() as db:
        if db.scalar(select(User).where(func.lower(User.email) == email)):
            sys.exit(f"Esiste già un utente {email}")
        password = secrets.token_urlsafe(14)
        user = User(email=email, name=name, role="admin", password_hash=PasswordHash.recommended().hash(password))
        db.add(user)
        db.flush()
        core.audit(db, None, "utente.crea", "user", user.id, email=email, ruolo="admin", origine="cli")
        db.commit()
    print(f"Amministratore creato\n  email:    {email}\n  password: {password}\n(salvala ora: non verrà mostrata di nuovo)")


def reset_password(email: str) -> None:
    email = email.strip().lower()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == email))
        if not user:
            sys.exit(f"Nessun utente {email}")
        password = secrets.token_urlsafe(14)
        user.password_hash = PasswordHash.recommended().hash(password)
        user.failed_logins = 0
        user.locked_until = None
        user.session_epoch = (user.session_epoch or 0) + 1   # logs out every open session
        core.audit(db, None, "utente.reset_password", "user", user.id, origine="cli")
        db.commit()
    print(f"Password reimpostata\n  email:    {email}\n  password: {password}\n(salvala ora: non verrà mostrata di nuovo)")


def main() -> None:
    p = argparse.ArgumentParser(prog="ibru")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("create-admin")
    a.add_argument("--email", required=True)
    a.add_argument("--name", required=True)
    r = sub.add_parser("reset-password")
    r.add_argument("--email", required=True)
    args = p.parse_args()
    if args.cmd == "create-admin":
        create_admin(args.email, args.name)
    elif args.cmd == "reset-password":
        reset_password(args.email)


if __name__ == "__main__":
    main()
