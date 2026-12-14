#!/usr/bin/env bash
# Met à jour les trois conteneurs de production (api, mcp, worker) sur une
# version publiée, par SSH depuis la machine qui lance le script. Mêmes étapes
# que .github/workflows/deploy.yml : fichiers de la pile, pull, instantané
# avant migration, redémarrage, contrôle.
#
#   update.sh [--dry-run] [--yes] [vX.Y.Z]   (défaut : la dernière version v*)
#   update.sh --status                        version en service, rien ne change
#
# Rien de la production n'est dans ce dépôt. Les réglages viennent de
# l'environnement ou d'un fichier local, hors dépôt :
#   ${ARPENT_PROD_CONFIG:-~/.config/arpent/prod.env}
# qui définit :
#   ARPENT_PROD_SSH      cible ssh (de préférence un alias de ~/.ssh/config)
#   ARPENT_PROD_DIR      dossier de l'hôte qui contient compose.yml, .env, data/
#   ARPENT_PROD_URL      https://… du site, pour le contrôle final
#   ARPENT_PROD_SMOKE_PASSWORD  (facultatif) mot de passe de l'admin de smoke :
#                        avec lui, deploy/smoke.sh complet ; sans lui, /healthz
#   ARPENT_PROD_SMOKE_EMAIL     (facultatif, défaut smoke@arpent.test)
set -euo pipefail

IMAGE_REPO=ghcr.io/wardenpro/arpent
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
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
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
: "${ARPENT_PROD_DIR:?absent : le définir dans $CONFIG}"
: "${ARPENT_PROD_URL:?absent : le définir dans $CONFIG}"
TARGET=$ARPENT_PROD_SSH DIR=$ARPENT_PROD_DIR URL=${ARPENT_PROD_URL%/}

# Le dossier distant passe entre apostrophes dans les commandes ssh.
case "$DIR" in *"'"*) die "ARPENT_PROD_DIR ne doit pas contenir d'apostrophe" ;; esac

remote() { ssh -o BatchMode=yes "$TARGET" "$@"; }

running_image() {
  # shellcheck disable=SC2029  # $DIR s'étend ici, volontairement
  remote "cd '$DIR' && id=\$(docker compose -f compose.yml ps -q api) && \
    [ -n \"\$id\" ] && docker inspect --format '{{.Config.Image}}' \"\$id\"" 2>/dev/null || echo "(rien en service)"
}

step "hôte de production"
remote true || die "ssh $TARGET ne répond pas (clé, alias, VPN ?)"
# shellcheck disable=SC2029
remote "test -f '$DIR/compose.yml' && test -f '$DIR/.env'" ||
  die "$DIR/compose.yml ou $DIR/.env absent sur l'hôte"
CURRENT=$(running_image)
echo "  en service : $CURRENT"

if [ "$STATUS" = 1 ]; then
  # shellcheck disable=SC2029
  remote "cd '$DIR' && docker compose -f compose.yml ps --format 'table {{.Service}}\t{{.Image}}\t{{.Status}}'"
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

# Les fichiers de la pile tels qu'ils sont dans la version, pas dans la copie
# de travail : .env, data/ et config/ restent ceux de l'hôte.
STACK=$(mktemp -d)
trap 'rm -rf "$STACK"' EXIT
for f in compose.yml Caddyfile smoke.sh; do
  git -C "$ROOT" show "$TAG:deploy/$f" > "$STACK/$f"
done
chmod +x "$STACK/smoke.sh"

if [ "$DRY" = 1 ]; then
  step "--dry-run : rien n'a changé. Différences de la pile avec l'hôte :"
  for f in compose.yml Caddyfile smoke.sh; do
    # shellcheck disable=SC2029
    remote "cat '$DIR/$f' 2>/dev/null" | diff -u --label "hôte/$f" --label "$TAG/$f" - "$STACK/$f" || true
  done
  exit 0
fi

if [ "$YES" != 1 ]; then
  read -r -p "Mettre la production sur $TAG ? [o/N] " answer
  case "$answer" in o|O|oui|y|yes) ;; *) die "annulé" ;; esac
fi

step "fichiers de la pile ($TAG)"
scp -q -o BatchMode=yes "$STACK/compose.yml" "$STACK/Caddyfile" "$STACK/smoke.sh" "$TARGET:$DIR/"

step "pull ${SERVICES[*]}"
# Un jeton GitHub local, s'il y en a un, sert le temps du pull dans une config
# docker jetable ; sinon l'hôte utilise sa propre connexion à ghcr.io.
TOKEN=$(gh auth token 2>/dev/null || true)
if [ -n "$TOKEN" ]; then
  USER_GH=$(gh api user --jq .login 2>/dev/null || echo x)
  # shellcheck disable=SC2029
  printf '%s' "$TOKEN" | remote "set -e; cd '$DIR'; export DOCKER_CONFIG=\$(mktemp -d); \
    trap 'rm -rf \$DOCKER_CONFIG' EXIT; \
    docker login ghcr.io -u '$USER_GH' --password-stdin >/dev/null; \
    ARPENT_IMAGE='$IMAGE' docker compose -f compose.yml pull ${SERVICES[*]}"
else
  # shellcheck disable=SC2029
  remote "cd '$DIR' && ARPENT_IMAGE='$IMAGE' docker compose -f compose.yml pull ${SERVICES[*]}"
fi

step "instantané avant migration (data/backups/pre-deploy)"
# Un retour en arrière a besoin des données telles que la version d'avant les
# a laissées. Sauté au premier déploiement, quand rien ne tourne encore.
# shellcheck disable=SC2029
remote "cd '$DIR' && if [ -n \"\$(docker compose -f compose.yml ps -q api)\" ]; then \
  docker compose -f compose.yml exec -T api python -m arpent.backup /data/backups/pre-deploy; \
  else echo '  rien en service : pas d instantané'; fi"

step "redémarrage sur $TAG"
# shellcheck disable=SC2029
remote "cd '$DIR' && ARPENT_IMAGE='$IMAGE' docker compose -f compose.yml up -d --wait --wait-timeout 300"

step "contrôle"
if [ -n "${ARPENT_PROD_SMOKE_PASSWORD:-}" ]; then
  # Le mot de passe passe par stdin, jamais sur une ligne de commande que la
  # liste des processus de l'hôte montrerait.
  # shellcheck disable=SC2029
  printf '%s\n' "$ARPENT_PROD_SMOKE_PASSWORD" | remote "cd '$DIR' && IFS= read -r SMOKE_PASSWORD && \
    export SMOKE_PASSWORD SMOKE_EMAIL='${ARPENT_PROD_SMOKE_EMAIL:-smoke@arpent.test}' ARPENT_IMAGE='$IMAGE' && \
    ./smoke.sh '$URL'"
else
  for _ in $(seq 30); do curl -fsS -m 10 "$URL/healthz" >/dev/null 2>&1 && break; sleep 2; done
  curl -fsS -m 10 "$URL/healthz" | grep -q '"ok"' || die "$URL/healthz ne répond pas ok"
  echo "  $URL/healthz : ok (smoke complet sauté : ARPENT_PROD_SMOKE_PASSWORD absent)"
fi

NOW=$(running_image)
[ "$NOW" = "$IMAGE" ] || die "l'api tourne sur $NOW, pas sur $IMAGE"
printf '\nProduction sur %s (avant : %s).\n' "$TAG" "$CURRENT"
case "$CURRENT" in
  "$IMAGE_REPO":v*) printf 'Retour en arrière : %s %s\n' "$0" "${CURRENT##*:}" ;;
esac
