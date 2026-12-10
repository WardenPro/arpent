#!/usr/bin/env bash
# Smoke test of a running stack (deploy/compose.yml), end to end:
#   deploy/smoke.sh [https://arpent.example.org]
# Probes, fail-closed access, an admin login, a search, the MCP server's tool
# list, one chat message and the metrics. Needs SMOKE_EMAIL / SMOKE_PASSWORD
# for an admin it may create; never run it against data you care about with
# a real model configured: the chat message is a real (small) request.
# SMOKE_NO_DATA=1: the stack has no DVF/listings data yet (a first install);
# the search must then answer a clean 503, not fail otherwise.
set -euo pipefail

BASE=${1:-https://localhost}
HERE=$(cd "$(dirname "$0")" && pwd)
COMPOSE=(docker compose -f "$HERE/compose.yml")
EMAIL=${SMOKE_EMAIL:-smoke@arpent.test}
PASSWORD=${SMOKE_PASSWORD:-smoke password 2026}
# The smoke admin stays on the site: a known password is for local stacks only.
case "$BASE" in
  https://localhost|https://localhost/*|https://localhost:*|http://127.0.0.1*) ;;
  *) [ -n "${SMOKE_PASSWORD:-}" ] || { echo "SMOKE_PASSWORD requis hors de localhost"; exit 2; } ;;
esac
# -k: "localhost" is served by Caddy's own local CA.
CURL=(curl -sS -k --max-time 60)
JAR=$(mktemp)
trap 'rm -f "$JAR"' EXIT

step() { printf '• %s\n' "$*"; }
status() { "${CURL[@]}" -o /dev/null -w '%{http_code}' "$@"; }
expect() { local want=$1; shift; local got; got=$(status "$@"); [ "$got" = "$want" ] || { echo "  attendu $want, reçu $got : $*"; exit 1; }; }

step "probes"
# Caddy has no healthcheck: right after `up` it may still be getting its
# certificate. A minute, then the probe must answer.
for _ in $(seq 30); do "${CURL[@]}" -o /dev/null "$BASE/healthz" 2>/dev/null && break; sleep 2; done
"${CURL[@]}" "$BASE/healthz" | grep -q '"ok"'
expect 200 "$BASE/annonces"

step "HSTS and permissions policy"
HEADERS=$("${CURL[@]}" -D - -o /dev/null "$BASE/annonces")
grep -qi '^strict-transport-security: max-age=' <<<"$HEADERS" || { echo "  pas de HSTS"; exit 1; }
grep -qi '^permissions-policy:' <<<"$HEADERS" || { echo "  pas de Permissions-Policy"; exit 1; }

step "fail-closed: no session, no data; /metrics is not public"
expect 401 "$BASE/api/v1/listings"
expect 404 "$BASE/metrics"

step "admin account and login"
# -e NAME without a value: passed from the environment, not the command line.
if ! OUT=$(ARPENT_ADMIN_PASSWORD=$PASSWORD "${COMPOSE[@]}" exec -T -e ARPENT_ADMIN_PASSWORD api \
    arpent-api create-admin --email "$EMAIL" 2>&1); then
  # Already there is fine (a second run on the same data); anything else is
  # the failure, not the 401 of the login that follows.
  grep -q "existe déjà" <<<"$OUT" || { echo "  create-admin : $OUT"; exit 1; }
fi
CSRF=$("${CURL[@]}" -c "$JAR" -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}" "$BASE/api/v1/auth/login" |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')

step "a search"
if [ "${SMOKE_NO_DATA:-0}" = 1 ]; then
  expect 503 -b "$JAR" "$BASE/api/v1/listings?city=Nancy"
else
  "${CURL[@]}" -b "$JAR" --fail "$BASE/api/v1/listings?city=Nancy" | grep -q '"listings"'
fi

step "the MCP server lists its tools, to the token holder only"
"${COMPOSE[@]}" exec -T api python - <<'PY'
import asyncio, os, urllib.error, urllib.request
from arpent.assistant import agents, mcp_bridge

async def main() -> None:
    async with mcp_bridge.connect(agents.policy(None)) as box:
        names = {t.name for t in await box.tools()}
        assert "search_cache" in names, sorted(names)

asyncio.run(main())
try:  # the same server, without the token
    urllib.request.urlopen(urllib.request.Request(os.environ["ARPENT_MCP_URL"], data=b"{}"))
    raise SystemExit("le serveur MCP répond sans jeton")
except urllib.error.HTTPError as e:
    assert e.code == 401, e.code
PY

step "the API sees the visitor's address, not Caddy's"
"${COMPOSE[@]}" exec -T api python - <<'PY'
import socket
from sqlalchemy import select
from arpent.appdb import db
from arpent.appdb.models import AuditLog

with db.session() as s:
    query = select(AuditLog.ip).where(AuditLog.action == "login").order_by(AuditLog.id.desc())
    ip = s.scalars(query).first()
# A visitor on the host itself shows as the network's gateway: fine. What
# must not show is Caddy's own address, the same for every visitor.
caddy = socket.gethostbyname("caddy")
assert ip and ip != caddy, f"login audited from the proxy: {ip}"
PY

step "one chat message"
CHAT=$("${CURL[@]}" -b "$JAR" --fail -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{}' "$BASE/api/v1/chats" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
"${CURL[@]}" -b "$JAR" --fail -N -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"text":"Bonjour"}' "$BASE/api/v1/chats/$CHAT/messages" | grep -q '^event: done'

step "metrics on the private network"
"${COMPOSE[@]}" exec -T api python -c \
  "import urllib.request; assert b'arpent_http_requests_total' in urllib.request.urlopen('http://127.0.0.1:8003/metrics').read()"

echo "smoke OK : $BASE"
