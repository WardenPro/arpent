#!/usr/bin/env bash
# Met à jour les trois conteneurs de production (api, mcp, worker) sur une
# version publiée, par SSH depuis la machine qui lance le script. Mêmes étapes
# que .github/workflows/deploy.yml : image, instantané avant migration,
# redémarrage, contrôle.
#
#   update.sh [--dry-run] [--yes] [vX.Y.Z]   (défaut : la dernière version v*)
#   update.sh --status                        version en service, rien ne change
#
# Refuse de mettre à jour tant que la dernière CI de main (ci.yml) n'est pas
# terminée et verte ; --dry-run le dit sans refuser. Lu par gh, connecté.
#
# Rien de la production n'est dans ce dépôt. Les réglages viennent de
# l'environnement ou d'un fichier local, hors dépôt (mode 600) :
#   ${ARPENT_PROD_CONFIG:-~/.config/arpent/prod.env}
# Toujours :
#   ARPENT_PROD_SSH      cible ssh (de préférence un alias de ~/.ssh/config)
#   ARPENT_PROD_URL      https://… du site : /healthz y est contrôlé depuis ce poste
#   ARPENT_PROD_MODE     comment l'hôte fait tourner les conteneurs :
#     compose            (défaut) une copie de deploy/ : compose.yml, .env, data/ ;
#                        les fichiers de la pile sont remplacés par ceux de la version
#     compose-manager    le plugin Docker Compose Manager d'Unraid (ou toute pile
#                        compose propre à l'hôte) : son fichier n'est jamais remplacé,
#                        seule la référence de l'image y change
#     unraid-templates   des conteneurs créés depuis les modèles Unraid (dockerMan) :
#                        le <Repository> de chaque modèle change, puis Unraid
#                        recrée le conteneur (update_container)
#   ARPENT_PROD_SSH_BIN  (facultatif) client ssh à utiliser, par ex. celui de
#                        Windows pour passer par son ssh-agent ; scp est pris à côté
# Modes compose et compose-manager :
#   ARPENT_PROD_DIR           dossier de la pile sur l'hôte
#   ARPENT_PROD_COMPOSE_FILE  (facultatif) nom du fichier compose dans ce dossier ;
#                             défaut compose.yml, ou docker-compose.yml en compose-manager
#   ARPENT_PROD_SMOKE_PASSWORD (facultatif) mot de passe de l'admin de smoke :
#                             avec lui, deploy/smoke.sh complet si la pile s'y prête
#   ARPENT_PROD_SMOKE_EMAIL    (facultatif, défaut smoke@arpent.test)
# Mode unraid-templates :
#   ARPENT_PROD_API, ARPENT_PROD_MCP, ARPENT_PROD_WORKER   noms des trois conteneurs
#   ARPENT_PROD_TEMPLATES_DIR  (facultatif) défaut /boot/config/plugins/dockerMan/templates-user
#
# shellcheck disable=SC2029  # partout : les variables locales s'étendent avant
# l'envoi par ssh, volontairement ; leurs valeurs sont vérifiées avant usage.
set -euo pipefail

IMAGE_REPO=ghcr.io/wardenpro/arpent
GH_REPO=WardenPro/arpent
SERVICES=(api mcp worker)
ROOT=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)

die() { printf 'erreur : %s\n' "$*" >&2; exit 1; }
step() { printf '\n• %s\n' "$*"; }

DRY=0 YES=0 STATUS=0 TAG=
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --yes) YES=1 ;;
    --status) STATUS=1 ;;
    -h|--help) awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; exit 0 ;;
    v*) [[ $arg =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "version attendue vX.Y.Z : $arg"; TAG=$arg ;;
    *) die "argument inconnu : $arg" ;;
  esac
done

CONFIG=${ARPENT_PROD_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/arpent/prod.env}
if [ -f "$CONFIG" ]; then
  # Les variables déjà dans l'environnement gardent la main sur le fichier.
  while IFS='=' read -r key value; do
    case "$key" in ARPENT_PROD_*) ;; *) continue ;; esac
    value=${value%\"}; value=${value#\"}; value=${value%\'}; value=${value#\'}
    [ -n "${!key:-}" ] || export "$key=$value"
  done < <(grep -E '^[[:space:]]*ARPENT_PROD_[A-Z_]+=' "$CONFIG" | sed 's/^[[:space:]]*//')
fi
: "${ARPENT_PROD_SSH:?absent : le définir dans $CONFIG (voir l en-tête de ce script)}"
: "${ARPENT_PROD_URL:?absent : le définir dans $CONFIG}"
TARGET=$ARPENT_PROD_SSH URL=${ARPENT_PROD_URL%/}
MODE=${ARPENT_PROD_MODE:-compose}

# Ce qui passe entre apostrophes dans les commandes ssh n'en contient pas.
no_quote() { case "$2" in *"'"*) die "$1 ne doit pas contenir d'apostrophe" ;; esac; }

case "$MODE" in
  compose|compose-manager)
    : "${ARPENT_PROD_DIR:?absent : le définir dans $CONFIG}"
    DIR=$ARPENT_PROD_DIR
    if [ "$MODE" = compose ]; then FILE=${ARPENT_PROD_COMPOSE_FILE:-compose.yml}
    else FILE=${ARPENT_PROD_COMPOSE_FILE:-docker-compose.yml}; fi
    no_quote ARPENT_PROD_DIR "$DIR"
    [[ $FILE =~ ^[A-Za-z0-9._-]+$ ]] || die "ARPENT_PROD_COMPOSE_FILE : un nom de fichier, sans dossier : $FILE"
    ;;
  unraid-templates)
    TEMPLATES=${ARPENT_PROD_TEMPLATES_DIR:-/boot/config/plugins/dockerMan/templates-user}
    no_quote ARPENT_PROD_TEMPLATES_DIR "$TEMPLATES"
    declare -A CONTAINER=(
      [api]=${ARPENT_PROD_API:?absent : nom du conteneur api, à définir dans $CONFIG}
      [mcp]=${ARPENT_PROD_MCP:?absent : nom du conteneur mcp, à définir dans $CONFIG}
      [worker]=${ARPENT_PROD_WORKER:?absent : nom du conteneur worker, à définir dans $CONFIG}
    )
    for s in "${SERVICES[@]}"; do
      [[ ${CONTAINER[$s]} =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || die "nom de conteneur invalide : ${CONTAINER[$s]}"
    done
    UPDATE_CONTAINER=/usr/local/emhttp/plugins/dynamix.docker.manager/scripts/update_container
    ;;
  *) die "ARPENT_PROD_MODE inconnu : $MODE (compose, compose-manager ou unraid-templates)" ;;
esac

SSH=${ARPENT_PROD_SSH_BIN:-ssh}
SCP=$(dirname "$SSH")/$(basename "$SSH" | sed 's/ssh/scp/')
[ "$SSH" = ssh ] && SCP=scp
# Sous Git Bash, MSYS réécrirait les chemins distants (/boot/…) passés à un
# ssh Windows ; scp, lui, a besoin du chemin Windows des fichiers locaux.
remote() { MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' "$SSH" -o BatchMode=yes "$TARGET" "$@"; }
copy() { MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' "$SCP" -q -o BatchMode=yes "$@"; }
local_path() {
  if [[ $SCP == *.exe ]] && command -v cygpath >/dev/null; then cygpath -w "$1"; else printf '%s' "$1"; fi
}

# --- ce que chaque mode sait faire sur l'hôte --------------------------------

compose_cmd() {
  # Le projet compose des conteneurs en service, pour ne jamais en créer un second
  # à côté (Compose Manager nomme le projet d'après son dossier, pas toujours
  # comme `docker compose` le ferait).
  printf "cd '%s' && P=\$(docker ps -a --filter label=com.docker.compose.project.working_dir='%s' \
--format '{{.Label \"com.docker.compose.project\"}}' | head -n 1) && \
F='-f %s' && { [ ! -f docker-compose.override.yml ] || [ '%s' = compose.yml ] || F=\"\$F -f docker-compose.override.yml\"; } && \
C=\"docker compose \$F \${P:+-p \$P}\"" "$DIR" "$DIR" "$FILE" "$FILE"
}

running_image() {
  case "$MODE" in
    unraid-templates)
      remote "docker inspect --format '{{.Config.Image}}' '${CONTAINER[api]}'" 2>/dev/null ;;
    *)
      remote "$(compose_cmd) && id=\$(\$C ps -q api) && [ -n \"\$id\" ] && \
        docker inspect --format '{{.Config.Image}}' \"\$id\"" 2>/dev/null ;;
  esac || echo "(rien en service)"
}

check_host() {
  case "$MODE" in
    compose)
      remote "test -f '$DIR/$FILE' && test -f '$DIR/.env'" || die "$DIR/$FILE ou $DIR/.env absent sur l'hôte" ;;
    compose-manager)
      remote "test -f '$DIR/$FILE'" || die "$DIR/$FILE absent sur l'hôte"
      remote "grep -q '$IMAGE_REPO' '$DIR/$FILE'" || die "$DIR/$FILE ne nomme pas l'image $IMAGE_REPO" ;;
    unraid-templates)
      remote "test -x '$UPDATE_CONTAINER'" || die "$UPDATE_CONTAINER absent : l'hôte n'est pas un Unraid ?"
      for s in "${SERVICES[@]}"; do
        local t="$TEMPLATES/my-${CONTAINER[$s]}.xml"
        remote "grep -q '<Name>${CONTAINER[$s]}</Name>' '$t' && \
          grep -qE '<Repository>$IMAGE_REPO(:[^<]*)?</Repository>' '$t'" ||
          die "$t absent, ou qui ne crée pas ${CONTAINER[$s]} depuis $IMAGE_REPO"
      done ;;
  esac
}

show_status() {
  case "$MODE" in
    unraid-templates)
      remote "docker ps -a --filter name='^/(${CONTAINER[api]}|${CONTAINER[mcp]}|${CONTAINER[worker]})\$' \
        --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}'; echo; \
        for n in ${CONTAINER[*]}; do printf 'modèle %s : ' \$n; \
        grep -oE '<Repository>[^<]*</Repository>' '$TEMPLATES/my-'\$n'.xml'; done" ;;
    *)
      remote "$(compose_cmd) && \$C ps --format 'table {{.Service}}\t{{.Image}}\t{{.Status}}'" ;;
  esac
}

# Le diff d'un fichier de l'hôte avec la même ligne d'image changée : il montre
# exactement ce que la mise à jour écrira. -U0 : rien d'autre que les lignes
# changées, jamais une variable voisine d'un modèle.
IMAGE_SED="s#$IMAGE_REPO(:[A-Za-z0-9._-]+)?(@sha256:[0-9a-f]+)?#\$IMAGE#g"
REPO_SED="s#<Repository>$IMAGE_REPO(:[^<]*)?</Repository>#<Repository>\$IMAGE</Repository>#"
preview_edit() {  # fichier distant, expression sed (avec $IMAGE)
  local expr=${2//\$IMAGE/$IMAGE}
  remote "sed -E '$expr' '$1' | diff -U0 --label 'hôte/$(basename "$1")' --label 'après' '$1' - || true"
}

dry_run() {
  case "$MODE" in
    compose)
      step "--dry-run : rien n'a changé. Différences de la pile avec l'hôte :"
      for f in compose.yml Caddyfile smoke.sh; do
        local name=$f; [ "$f" = compose.yml ] && name=$FILE
        remote "cat '$DIR/$name' 2>/dev/null" | diff -u --label "hôte/$name" --label "$TAG/$f" - "$STACK/$f" || true
      done ;;
    compose-manager)
      step "--dry-run : rien n'a changé. $FILE de l'hôte comparé à deploy/compose.yml de $TAG"
      echo "  (pour information : il n'est pas remplacé, reporter à la main ce qui compte)"
      remote "cat '$DIR/$FILE'" | diff -u --label "hôte/$FILE" --label "$TAG/compose.yml" - "$STACK/compose.yml" || true
      step "ce que la mise à jour changera dans $FILE"
      preview_edit "$DIR/$FILE" "$IMAGE_SED" ;;
    unraid-templates)
      step "--dry-run : rien n'a changé. Ce que la mise à jour changera dans les modèles :"
      for s in "${SERVICES[@]}"; do preview_edit "$TEMPLATES/my-${CONTAINER[$s]}.xml" "$REPO_SED"; done ;;
  esac
  case "$CURRENT" in
    "$IMAGE_REPO":v*)
      step "changements de la configuration entre ${CURRENT##*:} et $TAG (à reporter sur l'hôte)"
      git -C "$ROOT" diff "${CURRENT##*:}" "$TAG" -- deploy/compose.yml .env.example || true ;;
  esac
}

pull_image() {
  # Un jeton GitHub local, s'il y en a un, sert le temps du pull dans une config
  # docker jetable ; sinon l'hôte utilise sa propre connexion à ghcr.io (l'image
  # est publique). Rien n'est enregistré sur l'hôte.
  local pull=$1 token user
  token=$(gh auth token 2>/dev/null || true)
  if [ -n "$token" ]; then
    user=$(gh api user --jq .login 2>/dev/null || echo x)
    printf '%s' "$token" | remote "set -e; export DOCKER_CONFIG=\$(mktemp -d); \
      trap 'rm -rf \$DOCKER_CONFIG' EXIT; \
      docker login ghcr.io -u '$user' --password-stdin >/dev/null; $pull"
  else
    remote "$pull"
  fi
}

wait_ready() {  # conteneur : healthy s'il a un healthcheck, sinon running
  remote "for _ in \$(seq 150); do \
    s=\$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' '$1'); \
    case \$s in healthy|running) echo '  $1 : '\$s; exit 0 ;; unhealthy|exited|dead) break ;; esac; sleep 2; done; \
    echo '  $1 : '\$s; docker logs --tail 50 '$1'; exit 1" || die "$1 n'a pas démarré sur $IMAGE"
}

deploy_compose() {
  if [ "$MODE" = compose ]; then
    step "fichiers de la pile ($TAG)"
    copy "$(local_path "$STACK/compose.yml")" "$TARGET:$DIR/$FILE"
    copy "$(local_path "$STACK/Caddyfile")" "$(local_path "$STACK/smoke.sh")" "$TARGET:$DIR/"
  else
    # Le fichier de l'hôte reste le sien (Caddy retiré, chemins de l'hôte…) :
    # seule la référence de l'image change, copie de l'ancien à côté.
    step "image dans $FILE ($TAG)"
    remote "cp '$DIR/$FILE' '$DIR/$FILE.before-$TAG' && sed -E -i '${IMAGE_SED//\$IMAGE/$IMAGE}' '$DIR/$FILE'"
  fi

  step "pull ${SERVICES[*]}"
  pull_image "$(compose_cmd) && ARPENT_IMAGE='$IMAGE' \$C pull ${SERVICES[*]}"

  step "instantané avant migration (/data/backups/pre-deploy)"
  # Un retour en arrière a besoin des données telles que la version d'avant les
  # a laissées. Sauté au premier déploiement, quand rien ne tourne encore.
  remote "$(compose_cmd) && if [ -n \"\$(\$C ps -q api)\" ]; then \
    \$C exec -T api python -m arpent.backup /data/backups/pre-deploy; \
    else echo '  rien en service : pas d instantané'; fi"

  step "redémarrage sur $TAG"
  remote "$(compose_cmd) && ARPENT_IMAGE='$IMAGE' \$C up -d --wait --wait-timeout 300 ${SERVICES[*]}"
}

deploy_templates() {
  step "pull $IMAGE"
  pull_image "docker pull -q '$IMAGE'"

  step "instantané avant migration (/data/backups/pre-deploy)"
  remote "if [ \"\$(docker inspect --format '{{.State.Running}}' '${CONTAINER[api]}' 2>/dev/null)\" = true ]; then \
    docker exec '${CONTAINER[api]}' python -m arpent.backup /data/backups/pre-deploy; \
    else echo '  ${CONTAINER[api]} arrêté : pas d instantané'; fi"

  # L'ordre de compose.yml : mcp, puis l'api (qui migre app.db) prête, puis le worker.
  for s in mcp api worker; do
    local name=${CONTAINER[$s]} t="$TEMPLATES/my-${CONTAINER[$s]}.xml"
    step "$name sur $TAG"
    # Copie du modèle d'avant hors du dossier des modèles (Unraid lirait un
    # second my-*.xml), puis le seul <Repository> change.
    remote "mkdir -p '$TEMPLATES/../arpent-before-deploy' && \
      cp '$t' '$TEMPLATES/../arpent-before-deploy/my-$name.xml.before-$TAG' && \
      sed -E -i '${REPO_SED//\$IMAGE/$IMAGE}' '$t' && grep -q '<Repository>$IMAGE</Repository>' '$t'" ||
      die "modèle $t non modifié"
    # Ce qu'Unraid fait pour « mettre à jour » : relit le modèle, pull, arrête,
    # supprime et recrée le conteneur avec ses chemins, ports, variables et
    # réseaux, et le relance s'il tournait.
    remote "'$UPDATE_CONTAINER' '$name' >/dev/null"
    [ "$(remote "docker inspect --format '{{.Config.Image}}' '$name'")" = "$IMAGE" ] ||
      die "$name n'a pas été recréé sur $IMAGE"
    wait_ready "$name"
  done
}

ci_green() {
  # La production ne prend une version que si la dernière CI de main est
  # terminée et verte : en cours, annulée ou rouge, on attend.
  local run status conclusion sha url
  command -v gh >/dev/null || die "gh absent : impossible de lire la CI de main"
  run=$(gh run list --repo "$GH_REPO" --workflow ci.yml --branch main --limit 1 \
    --json status,conclusion,headSha,url --jq '.[0] | "\(.status)|\(.conclusion)|\(.headSha[0:7])|\(.url)"') ||
    die "gh run list a échoué (gh auth status ?)"
  [ -n "$run" ] || die "aucune CI sur main"
  IFS='|' read -r status conclusion sha url <<<"$run"
  if [ "$status" = completed ] && [ "$conclusion" = success ]; then
    echo "  CI de main verte ($sha)"
    return 0
  fi
  echo "  CI de main pas verte : ${conclusion:-$status} ($sha) $url"
  return 1
}

smoke_usable() {
  # deploy/smoke.sh pilote la pile par `docker compose -f compose.yml exec api`
  # et vérifie l'adresse vue derrière le service caddy.
  [ "$MODE" != unraid-templates ] && [ "$FILE" = compose.yml ] &&
    remote "$(compose_cmd) && \$C config --services | grep -qx caddy"
}

# --- déroulé -----------------------------------------------------------------

step "hôte de production ($MODE)"
remote true || die "ssh $TARGET ne répond pas (clé, alias, VPN, ssh-agent ?)"
check_host
CURRENT=$(running_image)
echo "  en service : $CURRENT"

if [ "$STATUS" = 1 ]; then
  show_status
  exit 0
fi

step "version à déployer"
git -C "$ROOT" fetch --quiet --tags origin || die "git fetch --tags a échoué"
if [ -z "$TAG" ]; then
  TAG=$(git -C "$ROOT" tag --list 'v[0-9]*.[0-9]*.[0-9]*' | sort -V | tail -n 1)
  [ -n "$TAG" ] || die "aucune version v* dans le dépôt"
fi
git -C "$ROOT" rev-parse --verify --quiet "refs/tags/$TAG" >/dev/null || die "le tag $TAG n'existe pas"
IMAGE="$IMAGE_REPO:$TAG"
echo "  $CURRENT  →  $IMAGE"
if [ "$CURRENT" = "$IMAGE" ]; then
  echo "  déjà en service : rien à faire (relancer quand même avec un autre tag pour revenir en arrière)"
  exit 0
fi

step "CI de main"
if ! ci_green; then
  [ "$DRY" = 1 ] || die "mise à jour refusée tant que la CI de main n'est pas verte"
  echo "  (--dry-run : la mise à jour sera refusée tant qu'elle ne l'est pas)"
fi

# Les fichiers de la pile tels qu'ils sont dans la version, pas dans la copie
# de travail : .env, data/ et config/ restent ceux de l'hôte.
STACK=$(mktemp -d)
trap 'rm -rf "$STACK"' EXIT
for f in compose.yml Caddyfile smoke.sh; do
  git -C "$ROOT" show "$TAG:deploy/$f" > "$STACK/$f"
done

if [ "$DRY" = 1 ]; then
  dry_run
  exit 0
fi

if [ "$YES" != 1 ]; then
  read -r -p "Mettre la production sur $TAG ? [o/N] " answer
  case "$answer" in o|O|oui|y|yes) ;; *) die "annulé" ;; esac
fi

case "$MODE" in
  unraid-templates) deploy_templates ;;
  *) deploy_compose ;;
esac

step "contrôle"
for _ in $(seq 30); do curl -fsS -m 10 "$URL/healthz" >/dev/null 2>&1 && break; sleep 2; done
curl -fsS -m 10 "$URL/healthz" | grep -q '"ok"' || die "$URL/healthz ne répond pas ok"
echo "  $URL/healthz : ok"
if [ -z "${ARPENT_PROD_SMOKE_PASSWORD:-}" ]; then
  echo "  smoke complet sauté : ARPENT_PROD_SMOKE_PASSWORD absent"
elif ! smoke_usable; then
  echo "  smoke complet sauté : deploy/smoke.sh veut une pile compose.yml avec caddy, pas celle de l'hôte"
else
  # Le mot de passe passe par stdin, jamais sur une ligne de commande que la
  # liste des processus de l'hôte montrerait. bash : le dossier de la pile peut
  # être sur un système de fichiers sans bit d'exécution (la clé USB d'Unraid).
  copy "$(local_path "$STACK/smoke.sh")" "$TARGET:$DIR/smoke.sh"
  printf '%s\n' "$ARPENT_PROD_SMOKE_PASSWORD" | remote "cd '$DIR' && IFS= read -r SMOKE_PASSWORD && \
    export SMOKE_PASSWORD SMOKE_EMAIL='${ARPENT_PROD_SMOKE_EMAIL:-smoke@arpent.test}' ARPENT_IMAGE='$IMAGE' && \
    bash smoke.sh '$URL'"
fi

NOW=$(running_image)
[ "$NOW" = "$IMAGE" ] || die "l'api tourne sur $NOW, pas sur $IMAGE"
printf '\nProduction sur %s (avant : %s).\n' "$TAG" "$CURRENT"
case "$CURRENT" in
  "$IMAGE_REPO":v*) printf 'Retour en arrière : %s --yes %s\n' "$0" "${CURRENT##*:}" ;;
  *) [ "$MODE" != unraid-templates ] ||
       printf "Modèles d'avant (%s) : %s/../arpent-before-deploy/*.before-%s\n" "$CURRENT" "$TEMPLATES" "$TAG" ;;
esac
