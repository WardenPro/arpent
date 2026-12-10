#!/usr/bin/env bash
# Chaos test of a running stack (nightly, after deploy/smoke.sh, which creates
# the admin it logs in as): stops the MCP server, checks the site degrades
# cleanly, then that it recovers once the server is back; then a model that
# never answers.
#   deploy/chaos.sh [https://arpent.example.org]
# Degraded means: probes still green, the admin page says the MCP server is
# down, and a chat message still gets an answer (the assistant says it cannot
# search) instead of a 5xx or a stream that never ends. A silent model ends
# the turn at its provider's timeout with an `error` event, and the month's
# tokens do not move. That step needs the `silent` provider of
# deploy/smoke/providers.yaml, so it is skipped on a stack configured otherwise.
set -euo pipefail

BASE=${1:-https://localhost}
HERE=$(cd "$(dirname "$0")" && pwd)
COMPOSE=(docker compose -f "$HERE/compose.yml")
EMAIL=${SMOKE_EMAIL:-smoke@arpent.test}
PASSWORD=${SMOKE_PASSWORD:-smoke password 2026}
CURL=(curl -sS -k --max-time 90)
JAR=$(mktemp)
trap 'rm -f "$JAR"; "${COMPOSE[@]}" start mcp >/dev/null 2>&1 || true; docker rm -f arpent-silent >/dev/null 2>&1 || true' EXIT

step() { printf '• %s\n' "$*"; }
json() { python3 -c "import json,sys; print(json.load(sys.stdin)$1)"; }
mcp_ok() { "${CURL[@]}" -b "$JAR" --fail "$BASE/api/v1/admin/status" | json '["mcp"]["ok"]'; }
send() {  # send <model or empty>: prints the SSE stream of one new chat's first answer
  local id model=${1:+,\"model\":\"$1\"}
  id=$("${CURL[@]}" -b "$JAR" --fail -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
    -d '{}' "$BASE/api/v1/chats" | json '["id"]')
  "${CURL[@]}" -b "$JAR" --fail -N -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
    -d "{\"text\":\"Des appartements à Nancy ?\"$model}" "$BASE/api/v1/chats/$id/messages"
}
chat() { send "" | grep -q '^event: done'; }
tokens() { "${CURL[@]}" -b "$JAR" --fail "$BASE/api/v1/me/month" | json '["tokens"]'; }

CSRF=$("${CURL[@]}" -c "$JAR" --fail -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}" "$BASE/api/v1/auth/login" | json '["csrf_token"]')

step "MCP server stopped"
"${COMPOSE[@]}" stop mcp >/dev/null
"${CURL[@]}" --fail "$BASE/healthz" >/dev/null
[ "$(mcp_ok)" = False ] || { echo "  l'admin ne voit pas le MCP arrêté"; exit 1; }
chat || { echo "  le chat ne répond plus sans MCP"; exit 1; }

step "MCP server back"
"${COMPOSE[@]}" start mcp >/dev/null
for _ in $(seq 30); do [ "$(mcp_ok)" = True ] && break; sleep 2; done
[ "$(mcp_ok)" = True ] || { echo "  le MCP ne revient pas"; exit 1; }
chat

if "${CURL[@]}" -b "$JAR" --fail "$BASE/api/v1/assistant/models" | grep -q '"silent/muet"'; then
  step "model that never answers"
  # Same image and network as the stack: takes the connection, never replies.
  "${COMPOSE[@]}" run -d --rm --no-deps --name arpent-silent worker python -c \
    'import socket, time; s = socket.socket(); s.bind(("", 8080)); s.listen(8); time.sleep(600)' >/dev/null
  before=$(tokens)
  started=$SECONDS
  out=$(send silent/muet)
  grep -q '^event: error' <<<"$out" && grep -q 'délai de 3 s dépassé' <<<"$out" \
    || { echo "  pas d'erreur propre : $out"; exit 1; }
  ! grep -q '^event: \(token\|done\)' <<<"$out" || { echo "  réponse inattendue : $out"; exit 1; }
  [ $((SECONDS - started)) -lt 30 ] || { echo "  le délai du fournisseur n'est pas appliqué"; exit 1; }
  [ "$(tokens)" = "$before" ] || { echo "  le tour raté est compté dans le mois"; exit 1; }
  docker rm -f arpent-silent >/dev/null
else
  step "model that never answers: skipped (no silent provider configured)"
fi

echo "chaos OK : $BASE"
