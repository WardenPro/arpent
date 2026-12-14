---
name: maj-prod
description: Met à jour les trois conteneurs de production d'Arpent (api, mcp, worker) sur une version publiée, ou revient à une version précédente, par SSH depuis la machine de l'utilisateur. À utiliser quand on demande de déployer, mettre à jour, passer en production, faire un rollback ou de voir quelle version tourne en production.
---

# Mettre à jour la production

La production fait tourner trois conteneurs issus de la même image
`ghcr.io/wardenpro/arpent:<tag>` : `api`, `mcp`, `worker`. Une mise à jour les
passe sur une version **déjà publiée** (tag `vX.Y.Z` créé par `release.yml`,
image sur GHCR). Ce skill ne construit rien et ne publie rien.

Le script `update.sh` à côté de ce fichier fait les étapes de
`.github/workflows/deploy.yml` : image de la version, instantané
`/data/backups/pre-deploy` avant toute migration, redémarrage, contrôle. La
façon de redémarrer dépend de la manière dont l'hôte fait tourner les
conteneurs (`ARPENT_PROD_MODE`) :

| Mode | L'hôte | Ce qui change sur l'hôte |
| --- | --- | --- |
| `compose` (défaut) | une copie de `deploy/` lancée par `docker compose` (`compose.yml`, `.env`, `data/`) | `compose.yml`, `Caddyfile`, `smoke.sh` remplacés par ceux de la version ; `ARPENT_IMAGE` le temps de `pull`/`up` |
| `compose-manager` | une pile compose propre à l'hôte, par ex. le plugin Docker Compose Manager d'Unraid | **seule** la référence de l'image dans son fichier compose (copie `.before-<tag>` à côté) ; le fichier n'est jamais remplacé par celui du dépôt |
| `unraid-templates` | des conteneurs créés depuis les modèles Unraid (`my-<nom>.xml` de dockerMan) | **seul** le `<Repository>` de chaque modèle (copie dans `arpent-before-deploy/` à côté du dossier des modèles), puis Unraid recrée le conteneur |

En `unraid-templates`, le script fait ce que fait le bouton « mettre à jour »
d'Unraid (`dynamix.docker.manager/scripts/update_container`) : relire le
modèle, pull, arrêter, supprimer et recréer le conteneur avec ses chemins,
ports, variables et réseaux, puis le relancer s'il tournait. Ordre : mcp, api
(qui migre `app.db`, attendue `healthy`), worker. L'instantané passe par
`docker exec <api> python -m arpent.backup /data/backups/pre-deploy`.

Pour savoir quel mode a l'hôte, sans lire de secret :
`docker ps --format '{{.Names}}\t{{.Image}}\t{{.Label "com.docker.compose.project.config_files"}}'`.
Troisième colonne vide et étiquette `net.unraid.docker.managed=dockerman` :
`unraid-templates`. Un fichier sous `/boot/config/plugins/compose.manager/projects/` :
`compose-manager`. Le `compose.yml` d'une copie de `deploy/` : `compose`.

## Aucune information de production dans le dépôt

Ce skill est versionné sur GitHub. Hôte, nom Tailscale, IP, utilisateur,
dossiers, noms de conteneurs, URL et mot de passe de smoke vivent
**uniquement** sur la machine de l'utilisateur :

- `~/.ssh/config` : un alias (par ex. `Host arpent-prod`) avec l'hôte,
  l'utilisateur (root, ou du groupe `docker`) et la clé ;
- `~/.config/arpent/prod.env` (ou le chemin de `ARPENT_PROD_CONFIG`), mode 600.
  Valeurs factices :

  ```bash
  ARPENT_PROD_SSH=arpent-prod
  ARPENT_PROD_URL=https://arpent.example.org      # /healthz y est contrôlé
  ARPENT_PROD_MODE=unraid-templates               # ou compose, compose-manager
  # facultatif : le ssh à utiliser, par ex. celui de Windows pour son ssh-agent
  # (Git Bash ne parle pas à l'agent Windows) ; scp est pris à côté
  # ARPENT_PROD_SSH_BIN=/c/Windows/System32/OpenSSH/ssh.exe

  # unraid-templates : les noms des trois conteneurs
  ARPENT_PROD_API=mon-api
  ARPENT_PROD_MCP=mon-mcp
  ARPENT_PROD_WORKER=mon-worker
  # ARPENT_PROD_TEMPLATES_DIR=/boot/config/plugins/dockerMan/templates-user   # défaut

  # compose, compose-manager : le dossier de la pile
  # ARPENT_PROD_DIR=/chemin/vers/la/pile
  # ARPENT_PROD_COMPOSE_FILE=docker-compose.yml   # défaut : compose.yml, ou
  #                                               # docker-compose.yml en compose-manager
  # ARPENT_PROD_SMOKE_PASSWORD=…                  # smoke.sh complet, si la pile s'y prête
  # ARPENT_PROD_SMOKE_EMAIL=…
  ```

Règles pour Claude :

- Ne jamais écrire ces valeurs dans un fichier du dépôt, un commit, une PR, un
  commentaire GitHub ni un message de commit. Avant de committer un changement
  de ce skill, relire `git diff` pour s'en assurer.
- Si le fichier manque, le dire et montrer le modèle ci-dessus : c'est à
  l'utilisateur de donner les valeurs. Ne pas deviner un hôte.
- Ne jamais lire ni afficher le `.env` de l'hôte, les variables d'environnement
  d'un conteneur (`docker inspect … Env`) ni un modèle XML en entier : ils
  contiennent les clés. Le script ne montre des modèles que les lignes qu'il
  change (`diff -U0`).

## Marche à suivre

Depuis la racine du dépôt (bash ; sous Windows, Git Bash).
`S=.claude/skills/maj-prod/update.sh` :

1. **État** : `$S --status` montre l'image en service, l'état des conteneurs
   et, en `unraid-templates`, le `<Repository>` de chaque modèle. Rien ne change.
2. **Choisir la version** : par défaut la dernière `vX.Y.Z` du dépôt (le script
   fait `git fetch --tags`). Vérifier que sa release est passée au vert (image
   publiée) : `gh api repos/WardenPro/arpent/releases/tags/<tag>`.
   **La production ne se met à jour que si la CI de `main` est verte** : la
   dernière exécution de `ci.yml` sur `main`, terminée et réussie. Le script le
   vérifie avec `gh` et refuse sinon (en cours, annulée ou rouge : attendre, ou
   corriger `main`). Ne jamais le contourner.
3. **Aperçu** : `$S --dry-run [vX.Y.Z]` affiche `en service → cible`, l'état
   de la CI de `main` (sans refuser) et ce qui
   changera sur l'hôte : diff de la pile (`compose`), diff de la ligne d'image
   et, pour information, l'écart du fichier de l'hôte avec `deploy/compose.yml`
   de la version (`compose-manager`), diff du `<Repository>` des modèles
   (`unraid-templates`). Quand la version en service est un tag, il montre aussi
   ce qui a changé dans `deploy/compose.yml` et `.env.example` entre les deux :
   une nouvelle variable est à ajouter à la main dans le `.env` ou les modèles
   de l'hôte. Le montrer à l'utilisateur.
4. **Demander l'accord** explicite de l'utilisateur pour *cette* version : la
   production est partagée, l'action se voit. Un accord donné pour une version
   ne vaut pas pour une autre.
5. **Déployer** : `$S --yes vX.Y.Z` (sans `--yes`, le script demande lui-même
   confirmation, ce qui bloque un shell non interactif). Durée : quelques
   minutes (pull, puis jusqu'à 5 min d'attente des healthchecks).
6. **Rapporter** : version d'avant, version d'après, résultat du contrôle
   (smoke complet ou seulement `/healthz`), et ce que le script imprime pour
   revenir en arrière.

Contrôle final : `/healthz` depuis la machine qui lance le script, toujours.
`deploy/smoke.sh` complet seulement avec `ARPENT_PROD_SMOKE_PASSWORD` et une
pile qui s'y prête (un `compose.yml` avec le service `caddy` : il pilote la pile
par `docker compose exec api` et vérifie l'adresse vue derrière Caddy). Il est
lancé par `bash smoke.sh`, le dossier pouvant être sur la clé USB d'Unraid
(FAT32, sans bit d'exécution). Jamais en `unraid-templates`.

## Retour en arrière

`$S --yes <tag précédent>`. Si la version d'avant n'était pas un tag (par ex.
`:latest`), les copies faites avant la mise à jour gardent l'ancienne
référence (`*.before-<tag>`, chemin imprimé par le script).

Si la version qu'on quitte a migré la base du site, le code plus ancien peut ne
pas la relire : restaurer alors l'instantané pris avant le déploiement, **avec
l'accord de l'utilisateur** (écrase les données écrites depuis). L'instantané
dit où est la base : `app-latest.dump` dans `/data/backups/pre-deploy` pour
Postgres, `app-latest.db` pour SQLite (`ls` du dossier, sans rien lire d'autre).

**Postgres** (`app-latest.dump`) : `arpent.backup restore` refuse cette base.
Restaurer **avant** de revenir à l'ancienne image, depuis l'api encore en
service : l'URL de la base est dans son environnement, la commande l'y lit sans
l'afficher (ne jamais la sortir par `docker inspect`). Puis revenir en arrière
aussitôt. Dans l'autre ordre, l'ancienne api démarrerait sur un schéma plus
récent que le sien et pourrait refuser de partir.

```bash
# sur l'hôte ; compose, compose-manager : `docker compose -f <fichier> exec -T api` au lieu de `docker exec <api>`
docker exec <api> sh -c 'pg_restore --clean --if-exists --no-owner --single-transaction \
  --dbname="$(printf %s "$ARPENT_APP_DB_URL" | sed s/+psycopg//)" /data/backups/pre-deploy/app-latest.dump'
# puis, depuis le poste
$S --yes <tag précédent>
```

`--single-transaction` : tout ou rien. Ce que le site écrit entre les deux
commandes reste dans la base restaurée.

**SQLite** (`app-latest.db`) : conteneurs arrêtés, puis `arpent.backup restore`,
qui remet aussi `listings.db`, les documents et le secret BrightData :

```bash
# compose, compose-manager (dans le dossier de la pile, ARPENT_IMAGE sur l'ancienne image)
docker compose -f <fichier> stop api mcp worker
docker compose -f <fichier> run --rm api python -m arpent.backup restore /data/backups/pre-deploy --force
# unraid-templates (modèles déjà revenus à l'ancienne image ; le conteneur jetable
# n'a pas les variables du modèle : les chemins par défaut de l'image, sous /data)
docker stop <worker> <mcp> <api>
docker run --rm --volumes-from <api> <ancienne image> python -m arpent.backup restore /data/backups/pre-deploy --force
docker start <mcp> <api> <worker>
```

## En cas d'échec

- `ssh … ne répond pas` : alias, clé, réseau (Tailscale), ssh-agent (une clé à
  phrase de passe a besoin de l'agent : sous Windows, `ARPENT_PROD_SSH_BIN` vers
  le ssh de Windows). Ne rien changer à la config SSH de l'utilisateur sans lui
  demander.
- `pull` refusé : l'hôte n'atteint pas `ghcr.io`. Le script n'enregistre jamais
  de jeton sur l'hôte (config docker jetable, le temps du pull).
- Un conteneur ne démarre pas (`up --wait`, ou `healthy` attendu en
  `unraid-templates`) : le script montre ses 50 dernières lignes de log.
  Rapporter et proposer le retour en arrière plutôt que de corriger en
  production.
- Le smoke échoue : la nouvelle version tourne quand même ; rapporter l'étape
  en échec et proposer le retour en arrière.

## À savoir

- En `compose`, `ARPENT_IMAGE` n'est pas écrit dans le `.env` de l'hôte (comme
  dans `deploy.yml`) : un `docker compose up -d` lancé plus tard à la main sans
  lui repartirait sur `:latest`, qui est aussi la dernière release. En
  `compose-manager` et `unraid-templates`, la version est écrite dans le
  fichier ou le modèle : un redémarrage depuis l'interface d'Unraid la garde.
- L'autre chemin est le workflow *Deploy* (Actions → Deploy → Run workflow,
  environnement `production`), quand les environnements GitHub sont configurés
  et l'hôte une pile `compose`. Ce skill sert quand on déploie depuis son poste.
