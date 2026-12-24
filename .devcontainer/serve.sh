#!/usr/bin/env bash
# Keeps Arpent running in the dev workspace after the terminal or `coder ssh`
# session that started it has gone, so it can be reached through a port
# forward for testing. Installed as `arpent-serve` by post-create.sh.
#
#   arpent-serve demo     the demo site on 8010 (throwaway world, opens signed in)
#   arpent-serve site     the real site: arpent-mcp --http on 8000, arpent-api on 8003
#   arpent-serve status   what is running
#   arpent-serve logs     the last lines of each log
#   arpent-serve stop     stop everything
#   ARPENT_DEMO_PORT=8020 arpent-serve demo   the demo on another port
#
# Everything listens on 127.0.0.1: Coder's port forward goes through the
# workspace agent, and arpent-mcp refuses any other address without a token.
# A port another server holds is refused, never taken for this one's.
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
    demo) echo "${ARPENT_DEMO_PORT:-8010}" ;;
    mcp) echo 8000 ;;
    api) echo 8003 ;;
  esac
}

# A pid file outlives a restart of the workspace, and its number may then
# belong to anything, even a command run in this tree: only a process that
# carries the mark launch gives it is taken for the service.
running() {
  local pid
  pid=$(cat "$RUN/$1.pid" 2>/dev/null) || return 1
  # grep reads the NUL-separated entries itself (-z). Behind a pipe, it left at
  # the first match while tr was still writing a large environment: tr died of
  # SIGPIPE and, under pipefail, a running service was reported stopped.
  grep -Fxqz -- "ARPENT_SERVE=$1@$PWD" "/proc/$pid/environ" 2>/dev/null
}

# The port the service was started on, which may not be today's default.
started_port() {
  cat "$RUN/$1.port" 2>/dev/null || port_of "$1"
}

# Checked before anything else: a server another tree or session left on the
# port would answer wait_http as if it were the one just started.
free_port() {
  local name=$1 port
  port=$(port_of "$name")
  if running "$name"; then
    if [ "$(started_port "$name")" != "$port" ]; then
      echo "$name tourne déjà sur le port $(started_port "$name") : arpent-serve stop d'abord" >&2
      exit 1
    fi
    return 0
  fi
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
    echo "$name : le port $port est déjà pris par un autre serveur" >&2
    exit 1
  fi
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
  port_of "$name" >"$RUN/$name.port"
  # shellcheck disable=SC2016 # expanded by the inner bash, on purpose
  ARPENT_SERVE="$name@$PWD" setsid -f bash -c 'echo $$ > "$0"; exec "$@"' "$RUN/$name.pid" "$@" \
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
  local port
  port=$(port_of demo)
  free_port demo
  need_spa
  # Signed in without the login page (e2e/autologin.py): the URL handed over
  # at the end of a task opens on its screen. Dev only, like this script.
  # ARPENT_DEMO_ACCOUNT=free opens it as someone without a subscription.
  launch demo .venv/bin/python e2e/server.py --port "$port" --auto-login "${ARPENT_DEMO_ACCOUNT:-admin}"
  wait_http demo "http://127.0.0.1:$port/healthz"
  echo "ouverte déjà connectée (compte de démo : demo@arpent.test / demo password 2026)"
}

serve_site() {
  free_port mcp
  free_port api
  need_spa
  load_env
  # Reference data missing or out of date: built in the background on a copy
  # of dvf.duckdb, swapped in when done (arpent/bootstrap.py; the first time,
  # about an hour). The worker does it in production. ARPENT_INIT=0 skips it.
  setsid -f .venv/bin/arpent-init >>"$LOGS/init.log" 2>&1 </dev/null
  echo "données de référence : vérifiées en arrière-plan (journal : $LOGS/init.log)"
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
      echo "$name : en marche (pid $(cat "$RUN/$name.pid"), port $(started_port "$name"))"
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
    rm -f "$RUN/$name.pid" "$RUN/$name.port"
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
    sed -n '6,11p' "$0" | sed 's/^# //' >&2
    exit 2
    ;;
esac
