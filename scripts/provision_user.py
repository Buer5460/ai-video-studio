from __future__ import annotations

import argparse
import re
import sys
import uuid
from getpass import getpass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv

load_dotenv(ROOT / ".env.local", override=False)

from app.db import SessionLocal
from app.models import Tenant, TenantMember, User
from app.schemas import validate_identifier
from app.security.passwords import hash_password


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Provision an invitation-only user and tenant membership."
    )
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--tenant-name", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--role", choices=("owner", "admin", "member"), default="owner")
    args = parser.parse_args()

    try:
        tenant_id = validate_identifier(args.tenant_id)
    except ValueError as exc:
        parser.error(str(exc))
    email = args.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        parser.error("email format is invalid")

    password = getpass("New password (minimum 12 characters): ")
    confirmation = getpass("Confirm password: ")
    if password != confirmation:
        parser.error("passwords do not match")
    try:
        password_hash = hash_password(password)
    except ValueError as exc:
        parser.error(str(exc))

    db = SessionLocal()
    try:
        if db.query(User).filter_by(email=email).first():
            print("User already exists; no changes made.")
            return 2
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            tenant = Tenant(id=tenant_id, name=args.tenant_name.strip())
            db.add(tenant)
            db.flush()
        user = User(
            id=f"user_{uuid.uuid4().hex}",
            email=email,
            password_hash=password_hash,
            status="active",
        )
        db.add(user)
        db.flush()
        db.add(
            TenantMember(
                tenant_id=tenant_id,
                user_id=user.id,
                role=args.role,
                status="active",
            )
        )
        db.commit()
        print("User provisioned. Password was neither stored in plaintext nor printed.")
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
