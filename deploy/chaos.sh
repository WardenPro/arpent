#!/usr/bin/env bash
# Chaos test of a running stack (nightly, after deploy/smoke.sh, which creates
# the admin it logs in as):
#   deploy/chaos.sh [https://arpent.example.org]
# 1. MCP server stopped: the site degrades cleanly, then recovers once the
#    server is back. Degraded means: probes still green, the admin page says
#    the MCP server is down, and a chat message still gets an answer (the
#    assistant says it cannot search) instead of a 5xx or a stream that never
#    ends.
# 2. API killed (SIGKILL, no clean shutdown) in the middle of a stream of
#    writes, then restarted: probes green, login works, every write it
#    acknowledged (2xx) is still there.
# 3. A model that never answers: the turn ends at its provider's timeout with
#    an `error` event, and the month's tokens do not move.
# 4. Worker killed (SIGKILL) while it waits on a model for an agent's run,
#    then restarted: a question queued while it was down gets its answer.
# After each kill, the SQLite files (app.db, listings.db) pass
# `PRAGMA integrity_check`, opened read-only from inside the stack's image.
# Steps 3 and 4 need the `silent` and `stalled` providers of
# deploy/smoke/providers.yaml: on a stack configured otherwise, step 3 is
# skipped and step 4 kills the worker between two runs.
set -euo pipefail

BASE=${1:-https://localhost}
HERE=$(cd "$(dirname "$0")" && pwd)
COMPOSE=(docker compose -f "$HERE/compose.yml")
EMAIL=${SMOKE_EMAIL:-smoke@arpent.test}
PASSWORD=${SMOKE_PASSWORD:-smoke password 2026}
CURL=(curl -sS -k --max-time 90)
WORK=$(mktemp -d)
JAR=$WORK/cookies
# Whatever failed, the stack is left running for the steps that follow.
trap 'rm -rf "$WORK"; "${COMPOSE[@]}" start mcp api worker >/dev/null 2>&1 || true; docker rm -f arpent-silent >/dev/null 2>&1 || true' EXIT

step() { printf '• %s\n' "$*"; }
json() { python3 -c "import json,sys; print(json.load(sys.stdin)$1)"; }
login() {
  CSRF=$("${CURL[@]}" -c "$JAR" --fail -H 'Content-Type: application/json' \
    -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}" "$BASE/api/v1/auth/login" | json '["csrf_token"]')
}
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
offered() { "${CURL[@]}" -b "$JAR" --fail "$BASE/api/v1/assistant/models" | grep -q "\"$1\""; }

probes() {  # after a restart: liveness, then readiness (SMOKE_NO_DATA=1: no data, not ready)
  for _ in $(seq 60); do "${CURL[@]}" -o /dev/null --fail "$BASE/healthz" 2>/dev/null && break; sleep 2; done
  "${CURL[@]}" --fail "$BASE/healthz" | grep -q '"ok"' || { echo "  /healthz ne revient pas"; exit 1; }
  [ "${SMOKE_NO_DATA:-0}" = 1 ] || "${CURL[@]}" --fail -o /dev/null "$BASE/readyz" \
    || { echo "  /readyz ne revient pas"; exit 1; }
}

integrity() {  # integrity <service>: PRAGMA integrity_check of the SQLite files, from that container
  "${COMPOSE[@]}" exec -T "$1" python - <<'PY'
import sqlite3
from arpent import backup

# The files a backup snapshots: no re-download brings them back.
app = backup.sqlite_file(backup.app_url())  # None: Postgres, which recovers on its own
files = [app] if app else []
if backup.listings_path().exists():
    files.append(backup.listings_path())
for path in files:
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            result = [row[0] for row in con.execute("PRAGMA integrity_check")]
        finally:
            con.close()
    except sqlite3.DatabaseError as e:  # too damaged to even be checked
        result = [str(e)]
    if result != ["ok"]:
        raise SystemExit(f"  {path} corrompue : {'; '.join(result[:5])}")
    print(f"  {path} : intègre")
PY
}

favorite() {  # favorite <id>: one write, prints its HTTP status (000: no answer at all)
  "${CURL[@]}" --max-time 10 -o /dev/null -w '%{http_code}' -b "$JAR" -X PUT \
    -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
    -d "{\"id\":\"$1\",\"title\":\"chaos\"}" "$BASE/api/v1/me/favorites/$1" 2>/dev/null || true
}
writes() {  # writes <prefix>: favourites one after another until told to stop
  local n=0
  while [ "$n" -lt 400 ] && [ -d "$WORK" ] && [ ! -e "$WORK/stop" ]; do
    n=$((n + 1))
    case $(favorite "$1$n") in
      2??) echo "$1$n" >>"$WORK/acked" ;;
      *) echo "$1$n" >>"$WORK/refused" ;;
    esac
  done
}
ids() {  # ids <file> <prefix>: the favourites of a GET whose id starts with <prefix>
  python3 -c 'import json, sys; print(" ".join(f["id"] for f in json.load(open(sys.argv[1]))
                                              if f["id"].startswith(sys.argv[2])))' "$1" "$2"
}

ask() {  # ask <model or empty>: a question to the first agent, answered by the worker; prints the run's id
  local agent model=${1:+,\"model\":\"$1\"}
  agent=$("${CURL[@]}" -b "$JAR" --fail "$BASE/api/v1/agents" | json '[0]["id"]')
  "${CURL[@]}" -b "$JAR" --fail -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
    -d "{\"question\":\"Des maisons à Nancy ?\"$model}" "$BASE/api/v1/agents/$agent/runs" | json '["id"]'
}
run_status() { "${CURL[@]}" -b "$JAR" --fail "$BASE/api/v1/runs/$1" | json '["status"]'; }
await_run() {  # await_run <run> <status> <seconds>
  local deadline=$((SECONDS + $3))
  while [ "$SECONDS" -lt "$deadline" ]; do [ "$(run_status "$1")" = "$2" ] && return; sleep 0.5; done
  echo "  question $1 : « $(run_status "$1") » au lieu de « $2 » après $3 s"
  exit 1
}

login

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

step "API killed mid-write, then restarted"
prefix=chaos-$(date +%s)-
touch "$WORK/acked" "$WORK/refused"
writes "$prefix" &
writer=$!
for _ in $(seq 150); do [ "$(wc -l <"$WORK/acked")" -ge 20 ] && break; sleep 0.2; done
[ "$(wc -l <"$WORK/acked")" -ge 20 ] || { echo "  les écritures n'aboutissent pas"; exit 1; }
"${COMPOSE[@]}" kill -s SIGKILL api >/dev/null
touch "$WORK/stop"
wait "$writer"
"${COMPOSE[@]}" start api >/dev/null
probes
login
"${CURL[@]}" -b "$JAR" --fail "$BASE/api/v1/me/favorites" >"$WORK/favorites"
kept=" $(ids "$WORK/favorites" "$prefix") "
lost=""
while read -r id; do [[ $kept == *" $id "* ]] || lost="$lost $id"; done <"$WORK/acked"
[ -z "$lost" ] || { echo "  écritures acquittées puis perdues :$lost"; exit 1; }
echo "  $(wc -l <"$WORK/acked") écritures acquittées, toutes là ; $(wc -l <"$WORK/refused") refusées pendant la coupure"
integrity api
# The account as smoke.sh left it: a second run must not reach the cap of favourites.
for id in $kept; do
  "${CURL[@]}" -b "$JAR" --fail -X DELETE -H "X-CSRF-Token: $CSRF" "$BASE/api/v1/me/favorites/$id"
done

if offered silent/muet || offered stalled/attente; then
  # Same image and network as the stack: takes the connection, never replies.
  "${COMPOSE[@]}" run -d --rm --no-deps --name arpent-silent worker python -c \
    'import socket, time; s = socket.socket(); s.bind(("", 8080)); s.listen(8); time.sleep(600)' >/dev/null
fi

if offered silent/muet; then
  step "model that never answers"
  before=$(tokens)
  started=$SECONDS
  out=$(send silent/muet)
  { grep -q '^event: error' <<<"$out" && grep -q 'délai de 3 s dépassé' <<<"$out"; } \
    || { echo "  pas d'erreur propre : $out"; exit 1; }
  ! grep -q '^event: \(token\|done\)' <<<"$out" || { echo "  réponse inattendue : $out"; exit 1; }
  [ $((SECONDS - started)) -lt 30 ] || { echo "  le délai du fournisseur n'est pas appliqué"; exit 1; }
  [ "$(tokens)" = "$before" ] || { echo "  le tour raté est compté dans le mois"; exit 1; }
else
  step "model that never answers: skipped (no silent provider configured)"
fi

if offered stalled/attente; then
  step "worker killed mid-answer, then restarted"
  # The worker takes the question and waits on a model that never replies.
  busy=$(ask stalled/attente)
  await_run "$busy" running 60
else
  step "worker killed between two runs, then restarted (no stalled provider configured)"
fi
# The service's own container only: `compose kill worker` would also kill
# arpent-silent, a one-off run of the same service, under the worker's feet.
docker kill -s SIGKILL "$("${COMPOSE[@]}" ps -q worker)" >/dev/null
queued=$(ask "")
"${COMPOSE[@]}" start worker >/dev/null
await_run "$queued" "done" 90
integrity worker
# The question the kill cut short is never replayed (assistant/runs.py): it
# stays « running » until its owner stops it. Stopped here, so that it does not
# hold one of the person's five pending questions.
if [ -n "${busy:-}" ] && [ "$(run_status "$busy")" = running ]; then
  chat_id=$("${CURL[@]}" -b "$JAR" --fail "$BASE/api/v1/runs/$busy" | json '["chat_id"]')
  "${CURL[@]}" -b "$JAR" --fail -X POST -H "X-CSRF-Token: $CSRF" "$BASE/api/v1/chats/$chat_id/stop"
  await_run "$busy" stopped 10
fi

echo "chaos OK : $BASE"
