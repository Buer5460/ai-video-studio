#!/usr/bin/env bash
# One-shot server bootstrap for the free public deployment.
# Must run on the Oracle Always Free Ubuntu ARM instance, inside the project directory.
#
# Required environment variables (injected securely, never printed by this script):
#   DOMAIN            full DuckDNS hostname, e.g. my-studio.duckdns.org
#   DUCKDNS_DOMAIN    the part before .duckdns.org, e.g. my-studio
#   DUCKDNS_TOKEN     DuckDNS token
#   DB_PASSWORD       PostgreSQL / DATABASE_URL password
#   ADMIN_EMAIL       first admin email
#   PROVISION_TENANT_ID / PROVISION_TENANT_NAME / PROVISION_PASSWORD
set -euo pipefail

for name in DOMAIN DUCKDNS_DOMAIN DUCKDNS_TOKEN DB_PASSWORD ADMIN_EMAIL PROVISION_TENANT_ID PROVISION_PASSWORD; do
  if [[ -z "${!name:-}" ]]; then
    echo "[bootstrap] missing required env: $name" >&2
    exit 1
  fi
done

echo "[bootstrap] preparing environment files (values are not printed)..."
cp .env.free.example .env.free
python3 - "$DOMAIN" "$DUCKDNS_DOMAIN" "$DUCKDNS_TOKEN" "$DB_PASSWORD" "$ADMIN_EMAIL" "$PROVISION_TENANT_ID" <<'PY'
import sys
from pathlib import Path

domain, duck_domain, duck_token, db_password, admin_email, tenant_id = sys.argv[1:7]
path = Path(".env.free")
lines = path.read_text(encoding="utf-8").splitlines()
replacements = {
    "DOMAIN": domain,
    "DUCKDNS_DOMAIN": duck_domain,
    "DUCKDNS_TOKEN": duck_token,
    "ALLOWED_HOSTS": domain,
    "DATABASE_URL": f"postgresql+psycopg://avstudio:{db_password}@db:5432/ai_video_studio",
    "PROVISION_EMAIL": admin_email,
    "PROVISION_TENANT_ID": tenant_id,
}
out = []
for line in lines:
    key = line.split("=", 1)[0] if "=" in line else ""
    if key in replacements:
        out.append(f"{key}={replacements[key]}")
    else:
        out.append(line)
path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY

printf '%s' "$DB_PASSWORD" > deploy/secrets/postgres_password.txt
chmod 600 deploy/secrets/postgres_password.txt
chmod +x deploy/free/update_duckdns.sh

echo "[bootstrap] verifying compose configuration..."
docker compose -f docker-compose.free.yml --env-file .env.free config --quiet

echo "[bootstrap] starting services (this builds the image on first run)..."
docker compose -f docker-compose.free.yml --env-file .env.free up -d --build

echo "[bootstrap] waiting for health..."
for i in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    echo "[bootstrap] web service healthy"
    break
  fi
  sleep 2
done

echo "[bootstrap] done. Open https://$DOMAIN/login and sign in with $ADMIN_EMAIL."
echo "[bootstrap] DuckDNS hostname will be kept in sync every 5 minutes."
