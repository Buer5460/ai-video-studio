from __future__ import annotations

import argparse
import re
import secrets
import uuid
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv

load_dotenv(ROOT / ".env.local", override=False)

from app.auth import hash_api_key
from app.db import SessionLocal
from app.models import Tenant, TenantApiKey

ALLOWED_SCOPES = {"prompt:enhance", "prompt:analyze", "prompt:*"}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Issue a tenant-scoped Prompt API key; the raw key is written once to ignored local storage."
    )
    parser.add_argument("tenant_id")
    parser.add_argument(
        "--scope",
        action="append",
        choices=sorted(ALLOWED_SCOPES),
        required=True,
        help="May be repeated; use only the least privilege required.",
    )
    args = parser.parse_args()

    tenant_id = args.tenant_id
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", tenant_id):
        parser.error("tenant_id must use letters, digits, hyphens, or underscores")

    secret = secrets.token_urlsafe(32)
    key_id = f"key_{uuid.uuid4().hex}"
    output_dir = ROOT / ".local-secrets"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{tenant_id}-prompt-api-key.txt"
    if output_path.exists():
        print(
            "Refusing to overwrite an existing local key file; revoke/rotate it deliberately first."
        )
        return 2

    db = SessionLocal()
    try:
        if not db.get(Tenant, tenant_id):
            print("Tenant does not exist; create it before issuing a scoped API key.")
            return 2
        output_path.write_text(secret + "\n", encoding="utf-8")
        try:
            output_path.chmod(0o600)
        except OSError:
            # Windows ACLs inherit from the containing user profile directory.
            pass
        db.add(
            TenantApiKey(
                id=key_id,
                tenant_id=tenant_id,
                key_hash=hash_api_key(secret),
                label="prompt-assist-local",
                scopes=sorted(set(args.scope)),
                status="active",
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        if output_path.exists():
            output_path.unlink()
        raise
    finally:
        db.close()

    print(f"Prompt API key issued; raw token written once to ignored local file: {output_path.relative_to(ROOT)}")
    print("The raw token is not stored in the database, printed, or logged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
