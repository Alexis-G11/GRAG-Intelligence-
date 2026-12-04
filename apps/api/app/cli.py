import argparse
import getpass

from sqlalchemy import select

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import User


def create_admin(email: str, full_name: str) -> None:
    password = getpass.getpass("New administrator password (min 12 characters): ")
    confirm = getpass.getpass("Confirm password: ")
    if len(password) < 12 or password != confirm:
        raise SystemExit("Passwords must match and contain at least 12 characters.")
    with SessionLocal() as db:
        existing = db.scalar(select(User).where(User.role == "administrator"))
        if existing:
            raise SystemExit("An administrator already exists. Use the authenticated user-management API.")
        if db.scalar(select(User).where(User.email == email.lower())):
            raise SystemExit("That email address is already registered.")
        db.add(User(
            email=email.lower(),
            full_name=full_name,
            password_hash=hash_password(password),
            role="administrator",
        ))
        db.commit()
    print(f"Administrator account created for {email}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="GRAG Intelligence administrative commands")
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("create-admin")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    args = parser.parse_args()
    if args.command == "create-admin":
        create_admin(args.email, args.name)


if __name__ == "__main__":
    main()
