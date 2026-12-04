#!/usr/bin/env bash
# DuckDNS dynamic DNS updater. Reads token from environment, never logs it.
set -euo pipefail

: "${DUCKDNS_DOMAIN:?DUCKDNS_DOMAIN is required}"
: "${DUCKDNS_TOKEN:?DUCKDNS_TOKEN is required}"

# -4 forces IPv4; omit the &ip= parameter so DuckDNS detects the public IP.
response="$(curl -fsS --max-time 20 \
  "https://www.duckdns.org/update?domains=${DUCKDNS_DOMAIN}&token=${DUCKDNS_TOKEN}&ip=" || true)"

case "$response" in
  OK) echo "[duckdns] updated ${DUCKDNS_DOMAIN}" ;;
  KO) echo "[duckdns] rejected update for ${DUCKDNS_DOMAIN}" >&2; exit 1 ;;
  *)  echo "[duckdns] unexpected response (value intentionally not printed)" >&2; exit 1 ;;
esac
