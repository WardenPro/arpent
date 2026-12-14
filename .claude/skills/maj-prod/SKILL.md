---
name: maj-prod
description: Met à jour les trois conteneurs de production d'Arpent (api, mcp, worker) sur une version publiée, ou revient à une version précédente, par SSH depuis la machine de l'utilisateur. À utiliser quand on demande de déployer, mettre à jour, passer en production, faire un rollback ou de voir quelle version tourne en production.
---

# Mettre à jour la production

La production fait tourner `deploy/compose.yml` : trois conteneurs issus de la
même image `ghcr.io/wardenpro/arpent:<tag>` (`api`, `mcp`, `worker`) derrière
Caddy. Une mise à jour remplace l'image des trois par une version **déjà
publiée** (tag `vX.Y.Z` créé par `release.yml`, image sur GHCR). Ce skill ne
construit rien et ne publie rien.

Le script `update.sh` à côté de ce fichier fait les mêmes étapes que
`.github/workflows/deploy.yml` : fichiers de la pile de la version
(`compose.yml`, `Caddyfile`, `smoke.sh`), `pull` des trois services, instantané
`data/backups/pre-deploy` avant toute migration, `up -d --wait`, contrôle.

## Aucune information de production dans le dépôt

Ce skill est public. Hôte, utilisateur, dossier, URL et mot de passe de smoke
vivent **uniquement** sur la machine de l'utilisateur :

- `~/.ssh/config` : un alias (par ex. `Host arpent-prod`) avec l'hôte,
  l'utilisateur (du groupe `docker`) et la clé ;
- `~/.config/arpent/prod.env` (ou le chemin de `ARPENT_PROD_CONFIG`), mode 600 :

  ```bash
  ARPENT_PROD_SSH=arpent-prod
  ARPENT_PROD_DIR=/chemin/vers/la/pile      # contient compose.yml, .env, data/, config/
  ARPENT_PROD_URL=https://…
  # facultatif : smoke.sh complet (crée l'admin de smoke, un vrai message au modèle)
  # ARPENT_PROD_SMOKE_PASSWORD=…
  # ARPENT_PROD_SMOKE_EMAIL=…
  ```

Règles pour Claude :

- Ne jamais écrire ces valeurs dans un fichier du dépôt, un commit, une PR, un
  commentaire GitHub ni un message de commit. Ne pas les recopier dans la
  conversation au-delà de ce que le script affiche.
- Si le fichier manque, le dire et montrer le modèle ci-dessus avec des
  valeurs factices : c'est à l'utilisateur de le remplir. Ne pas deviner un hôte.
- Ne jamais lire ni afficher le `.env` de l'hôte : il contient les clés.

## Marche à suivre

Depuis la racine du dépôt (bash ; sous Windows, Git Bash ou l'espace Coder qui
a la clé SSH). `S=.claude/skills/maj-prod/update.sh` :

1. **État** : `$S --status` montre la version en service et l'état des
   conteneurs. Rien ne change.
2. **Choisir la version** : par défaut la dernière `vX.Y.Z` du dépôt (le script
   fait `git fetch --tags`). Vérifier que sa release est passée au vert (image
   publiée) : `gh api repos/WardenPro/arpent/releases/tags/<tag>`.
3. **Aperçu** : `$S --dry-run [vX.Y.Z]` affiche `version en service → cible`
   et le diff des fichiers de la pile entre l'hôte et la version. Le montrer à
   l'utilisateur, en signalant ce qui change dans `compose.yml` (nouvelle
   variable à mettre dans le `.env` de l'hôte, service ajouté…).
4. **Demander l'accord** explicite de l'utilisateur pour *cette* version : la
   production est partagée, l'action se voit. Un accord donné pour une version
   ne vaut pas pour une autre.
5. **Déployer** : `$S --yes vX.Y.Z` (sans `--yes`, le script demande lui-même
   confirmation, ce qui bloque un shell non interactif). Durée : quelques
   minutes (pull, puis jusqu'à 5 min d'attente des healthchecks).
6. **Rapporter** : version d'avant, version d'après, résultat du contrôle
   (smoke complet ou seulement `/healthz`), et la commande de retour en arrière
   que le script imprime.

## Retour en arrière

`$S --yes <tag précédent>`. Si la version qu'on quitte a migré `app.db`, le code
plus ancien peut ne pas la relire : restaurer alors l'instantané pris avant le
déploiement, pile arrêtée, **avec l'accord de l'utilisateur** (écrase les
données écrites depuis) :

```bash
docker compose -f compose.yml stop api mcp worker
docker compose -f compose.yml run --rm api python -m arpent.backup restore /data/backups/pre-deploy --force
```

(sur l'hôte, dans `ARPENT_PROD_DIR`, avec `ARPENT_IMAGE` sur l'ancienne image).

## En cas d'échec

- `ssh … ne répond pas` : alias, clé, réseau. Ne rien changer à la config SSH
  de l'utilisateur sans lui demander.
- `pull` refusé : l'hôte n'est pas connecté à `ghcr.io` et aucun `gh auth
  token` local n'est disponible. Le script n'enregistre jamais de jeton sur
  l'hôte (config docker jetable).
- `up --wait` en échec : lire `docker compose -f compose.yml logs --tail 100
  api mcp worker` sur l'hôte, rapporter, et proposer le retour en arrière plutôt
  que de corriger en production.
- Le smoke échoue : la nouvelle version tourne quand même ; rapporter l'étape
  en échec et proposer le retour en arrière.

## À savoir

- `ARPENT_IMAGE` n'est pas écrit dans le `.env` de l'hôte (comme dans
  `deploy.yml`) : un `docker compose up -d` lancé plus tard à la main sans lui
  repartirait sur `:latest`, qui est aussi la dernière release.
- L'autre chemin est le workflow *Deploy* (Actions → Deploy → Run workflow,
  environnement `production`), quand les environnements GitHub sont configurés.
  Ce skill sert quand on déploie depuis son poste.
