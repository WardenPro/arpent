#!/usr/bin/env bash
# Keeps Arpent running in the dev workspace after the terminal or `coder ssh`
# session that started it has gone, so it can be reached through a port
# forward for testing. Installed as `arpent-serve` by post-create.sh.
#
#   arpent-serve demo     the demo site on 8010 (throwaway world, demo account)
#   arpent-serve site     the real site: arpent-mcp --http on 8000, arpent-api on 8003
#   arpent-serve status   what is running
#   arpent-serve logs     the last lines of each log
#   arpent-serve stop     stop everything
#
# Everything listens on 127.0.0.1: Coder's port forward goes through the
# workspace agent, and arpent-mcp refuses any other address without a token.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
RUN=.cache/run
LOGS=.cache/logs
SERVICES="demo mcp api"
mkdir -p "$RUN" "$LOGS"

# Plain http behind the port forward: a Secure cookie would never come back.
export ARPENT_COOKIE_SECURE="${ARPENT_COOKIE_SECURE:-0}"

port_of() {
  case "$1" in
    demo) echo 8010 ;;
    mcp) echo 8000 ;;
    api) echo 8003 ;;
  esac
}

running() {
  local pid
  pid=$(cat "$RUN/$1.pid" 2>/dev/null) || return 1
  kill -0 "$pid" 2>/dev/null
}

# Started in a session of its own (setsid), so the hang-up sent when the
# terminal or the SSH connection closes does not reach it. The pid file is
# written by the process that then becomes the service (exec).
launch() {
  local name=$1
  shift
  if running "$name"; then
    echo "$name tourne déjà (pid $(cat "$RUN/$name.pid"))"
    return 0
  fi
  # shellcheck disable=SC2016 # expanded by the inner bash, on purpose
  setsid -f bash -c 'echo $$ > "$0"; exec "$@"' "$RUN/$name.pid" "$@" \
    >>"$LOGS/$name.log" 2>&1 </dev/null
  sleep 0.2
}

# Any HTTP answer will do (the MCP endpoint answers 4xx to a bare GET).
wait_http() {
  local name=$1 url=$2 code
  for _ in $(seq 60); do
    code=$(curl -s -o /dev/null -w '%{http_code}' "$url" || true)
    if [ "$code" != "000" ]; then
      echo "$name prêt sur $url"
      return 0
    fi
    running "$name" || break
    sleep 1
  done
  echo "$name n'a pas démarré ; fin de $LOGS/$name.log :" >&2
  tail -n 30 "$LOGS/$name.log" >&2
  return 1
}

need_spa() {
  if [ ! -f arpent/api/static/index.html ]; then
    echo "Le site n'est pas compilé : (cd frontend && npm run build)" >&2
    exit 1
  fi
}

# KEY=VALUE lines of .env, without running it as shell code. A variable
# already set in the environment wins, as in the MCP's own loader.
load_env() {
  [ -f .env ] || return 0
  local line key value
  while IFS= read -r line || [ -n "$line" ]; do
    [[ $line =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=(.*)$ ]] || continue
    key=${BASH_REMATCH[2]}
    value=$(echo "${BASH_REMATCH[3]}" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
    value=${value%\"}; value=${value#\"}; value=${value%\'}; value=${value#\'}
    if [ -z "${!key:-}" ]; then export "$key=$value"; fi
  done < .env
}

serve_demo() {
  need_spa
  launch demo .venv/bin/python e2e/server.py --port 8010
  wait_http demo http://127.0.0.1:8010/healthz
  echo "compte de démo : demo@arpent.test / demo password 2026"
}

serve_site() {
  need_spa
  load_env
  launch mcp env MCP_HTTP_HOST=127.0.0.1 MCP_HTTP_PORT=8000 .venv/bin/arpent-mcp --http
  wait_http mcp http://127.0.0.1:8000/mcp
  launch api .venv/bin/arpent-api --host 127.0.0.1 --port 8003
  wait_http api http://127.0.0.1:8003/healthz
  echo "premier compte : .venv/bin/arpent-api create-admin --email vous@exemple.fr"
}

status() {
  local name
  for name in $SERVICES; do
    if running "$name"; then
      echo "$name : en marche (pid $(cat "$RUN/$name.pid"), port $(port_of "$name"))"
    else
      echo "$name : arrêté"
    fi
  done
}

stop() {
  local name pid
  for name in $SERVICES; do
    if running "$name"; then
      pid=$(cat "$RUN/$name.pid")
      kill "$pid"
      for _ in $(seq 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
      echo "$name arrêté"
    fi
    rm -f "$RUN/$name.pid"
  done
}

logs() {
  local name
  for name in $SERVICES; do
    [ -f "$LOGS/$name.log" ] || continue
    echo "== $LOGS/$name.log"
    tail -n 20 "$LOGS/$name.log"
  done
}

case "${1:-}" in
  demo) serve_demo ;;
  site) serve_site ;;
  status) status ;;
  logs) logs ;;
  stop) stop ;;
  *)
    sed -n '6,10p' "$0" | sed 's/^# //' >&2
    exit 2
    ;;
esac
