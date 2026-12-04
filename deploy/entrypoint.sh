#!/usr/bin/env bash
set -euo pipefail

echo "[entrypoint] environment=${APP_ENV:-development} ark_mode=${ARK_MODE:-mock} publisher_mode=${PUBLISHER_MODE:-mock}"

# Apply database migrations before serving. Safe to re-run (idempotent).
echo "[entrypoint] applying database migrations..."
alembic upgrade head

# Optional production bootstrap of an invited owner account. Password is read
# from PROVISION_PASSWORD (injected at runtime), never printed by this script.
if [[ "${PROVISION_ENABLED:-false}" == "true" ]]; then
  if [[ -z "${PROVISION_EMAIL:-}" || -z "${PROVISION_TENANT_ID:-}" || -z "${PROVISION_PASSWORD:-}" ]]; then
    echo "[entrypoint] PROVISION_ENABLED=true requires PROVISION_EMAIL/PROVISION_TENANT_ID/PROVISION_PASSWORD" >&2
    exit 1
  fi
  echo "[entrypoint] provisioning invited owner (password from secret env, not logged)..."
  python - <<'PY'
import os
from app.db import SessionLocal
from app.models import Tenant, TenantMember, User
from app.schemas import validate_identifier
from app.security.passwords import hash_password

tenant_id = validate_identifier(os.environ["PROVISION_TENANT_ID"])
email = os.environ["PROVISION_EMAIL"].strip().lower()
db = SessionLocal()
try:
    existing = db.query(User).filter_by(email=email).first()
    if existing:
        # Keep the invited owner usable across redeploys: refresh password hash
        # and tenant membership from the injected secret environment.
        existing.password_hash = hash_password(os.environ["PROVISION_PASSWORD"])
        existing.status = "active"
        member = db.get(TenantMember, (tenant_id, existing.id))
        if not member:
            if not db.get(Tenant, tenant_id):
                db.add(Tenant(id=tenant_id, name=os.environ.get("PROVISION_TENANT_NAME", tenant_id)))
                db.flush()
            db.add(
                TenantMember(
                    tenant_id=tenant_id,
                    user_id=existing.id,
                    role="owner",
                    status="active",
                )
            )
        else:
            member.status = "active"
            member.role = "owner"
        db.commit()
        print("[provision] owner credentials refreshed")
    else:
        if not db.get(Tenant, tenant_id):
            db.add(Tenant(id=tenant_id, name=os.environ.get("PROVISION_TENANT_NAME", tenant_id)))
            db.flush()
        user = User(
            id=f"user_{os.urandom(16).hex()}",
            email=email,
            password_hash=hash_password(os.environ["PROVISION_PASSWORD"]),
            status="active",
        )
        db.add(user)
        db.flush()
        db.add(TenantMember(tenant_id=tenant_id, user_id=user.id, role="owner", status="active"))
        db.commit()
        print("[provision] owner account created")
finally:
    db.close()
PY
fi

exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port 8000 \
  --workers "${WEB_WORKERS:-1}" \
  --proxy-headers \
  --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"
