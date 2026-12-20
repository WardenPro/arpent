# Architecture et guide du contributeur

## Vue d'ensemble

```text
Sites d'annonces ── adapters/ ──► Listing/SearchResult
                         │                │
                         │                ├──► cache.py ──► store.py (SQLite)
                         │                └──► server.py (outils MCP)
                         │
DVF/DPE/Géorisques ── opendata.py ──► market.py / scoring.py / hedonic.py
                              │                         │
                              └──► duck.py ◄── web/ranking.py
                                       │            │
                                       └──► web/data.py ──► web/app.py ──► navigateur
```

Les annonces sont écrites par les outils MCP et l'indexeur. La carte lit la
base SQLite et les ventes DVF sans lancer de scraping. Ce partage par fichiers
est la frontière à préserver pour deux futurs services indépendants.

## Où travailler

| Besoin | Emplacement | Responsabilité |
| --- | --- | --- |
| Ajouter un site | `arpent/adapters/` et `schemas.py` | Convertir une page en modèle d'annonce commun. |
| Changer un transport | `browser.py`, `brd.py`, `proxy_client.py` | Réseau, navigateur, TLS et coût ; ne pas y calculer les scores. |
| Changer un outil MCP | `server.py` | Validation et orchestration des fonctions métier. |
| Changer le classement | `scoring.py`, `hedonic.py`, `market.py` | Modèles réutilisés par MCP et carte. |
| Adapter les scores à la carte | `web/ranking.py` | Cohortes et champs JSON de présentation. |
| Changer les lectures de la carte | `web/data.py` et `duck.py` | SQL de lecture et connexion DuckDB. |
| Changer l'API HTTP | `web/app.py` | Paramètres, réponses et protections HTTP. |
| Changer la recherche dans le cache | `tools/cache_search.py`, `tools/keywords.py` | Une seule fonction derrière l'outil MCP `search_cache` et `GET /api/v1/listings`. |
| Changer le site web (API) | `api/main.py`, `api/routers/`, `api/spa.py` | Routes `/api/v1/*`, sondes, service de la SPA. |
| Changer le site web (front) | `frontend/src/` | React + Vite + TS ; `npm run build` écrit dans `api/static/`. |
| Changer la page | `web/static/index.html`, `app.css`, `map.js`, `panels.js`, `dossier.js`, `interactions.js` | Structure, style, carte, panneaux, dossiers et événements. |
| Changer les écritures | `store.py`, `indexer/` | Schéma SQLite, historique, parcours des annonces. |
| Changer quand `search` repaie une zone | `freshness.py` | Zones lues, fenêtre de fraîcheur, un bail par zone. |

`web/data.py` conserve quelques réexports de `web/ranking.py` pour les
consommateurs existants ; les nouveaux appels doivent importer `ranking`
directement. La logique de notation reste dans `scoring.py` et `hedonic.py`.

## Entrées et données

- **MCP** : `python -m arpent.server`, l'exécutable `arpent-mcp` ou
  `run_mcp.sh`. Transport `stdio` par défaut.
- **Site web** : `python -m arpent.api` ou `arpent-api`. Écoute
  `127.0.0.1:8003` par défaut ; sert aussi la carte sur `/legacy`. Plan :
  [PLAN-WEB.md](PLAN-WEB.md).
- **Carte** : `python -m arpent.web`, `arpent-web` ou `ops/map.sh`. Écoute
  `127.0.0.1:8002` par défaut.
- **Indexeur** : `python -m arpent.indexer` ou `ops/index.sh`. Écrit dans
  SQLite et peut consommer des crédits BrightData.
- **Construction DVF** : `docker/dvf/` est un travail ponctuel produisant
  `dvf.duckdb`. Ce travail n'a besoin ni du serveur MCP ni de la page.

Les chemins `ARPENT_CACHE_DB` et `DVF_DB_PATH` sont configurables ; utiliser un
volume SQLite accessible en écriture au MCP/indexeur et en lecture à la carte,
et un volume DVF en lecture pour les deux. Chaque processus lit ses variables
d'environnement au démarrage. Voir `.env.example` pour un jeu minimal sans
identifiants. `BRD_PROXY_CA_BUNDLE` désigne le certificat de l'autorité du proxy
si celui-ci intercepte HTTPS ; laisser la vérification activée en production.

## Première contribution

```bash
python -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m ruff check .
.venv/bin/python -m pytest -q
```

Sous Windows, remplacer `.venv/bin/python` par `.venv/Scripts/python.exe`.
Les tests utilisent des données locales et des substituts DuckDB ; aucun compte
BrightData ni navigateur lancé n'est nécessaire. Les commandes de scraping
réelles nécessitent des accès et peuvent être facturées.

## Image Docker et exécution des agents

### Le paquet

Une seule image, `ghcr.io/wardenpro/arpent`, construite par
`deploy/Dockerfile` (SPA compilée dans la roue, pas de Node en production) et
publiée par `release.yml` à chaque fusion dont la CI de `main` passe et qui
change le site (version patch suivante, taguée sur le commit testé ; docs,
tests, CI ou skills seuls ne font pas de version : `scripts/release_scope.py`) ou à chaque tag `v*` poussé à la
main : scan trivy avant tout push, SBOM et provenance attachés, puis staging et
production via `deploy.yml`. Une seule image pour l'API, le serveur MCP et le
worker : même code, mêmes migrations, couches stockées une fois sur l'hôte. Le
nom d'image est écrit en minuscules : GHCR refuse `WardenPro`.

```bash
git tag v0.2.0 && git push origin v0.2.0   # saut mineur ou majeur ; les patchs sont automatiques
docker compose -f deploy/compose.yml up -d # tire l'image, ou la construit
```

La même image fait tourner trois processus, choisis par la commande :

| Service  | Commande         | Rôle                                         | Réplicable |
|----------|------------------|----------------------------------------------|------------|
| `api`    | `arpent-api`        | site, API, boucle des agents (SSE)           | oui, sans état hors base |
| `mcp`    | `arpent-mcp --http` | les outils, seul processus qui scrape        | oui, derrière un jeton |
| `worker` | `arpent-worker`     | alertes, sauvegardes, runs d'agents          | un seul pour les alertes ; les runs se partagent |

### Où tournent les agents aujourd'hui

```
navigateur ──SSE──▶ api : loop.run_turn ──HTTP MCP──▶ mcp : outils ──▶ BrightData / open data
                      │       │
                      │       └──▶ fournisseur LLM (providers.yaml : Anthropic, OpenRouter, Ollama…)
                      └── agent général : council.consult_agents
                              └─ 1 à 3 spécialistes en asyncio.gather, même processus
```

- Un **agent** est une ligne de la table `agents` : instructions, modèle,
  liste d'outils. Ce n'est pas un processus : c'est une configuration
  appliquée à la boucle (`assistant/loop.py`).
- La **liste d'outils est un plafond appliqué côté serveur**
  (`mcp_bridge.ToolPolicy`), jamais une consigne dans le prompt. Les outils
  payants exigent un opt-in que le modèle ne peut pas s'accorder.
- L'**agent général** n'a qu'un outil, `consult_agents`, qui lance les
  spécialistes en sous-boucles bornées (`SUB_MAX_CALLS`, `TIMEOUT_S`, jamais
  d'outil payant), deux tours au plus par question (`MAX_ROUNDS`). Il ne
  calcule rien lui-même : son prompt de base remplace le guide des outils MCP
  (qu'il ne peut pas appeler) par la consigne de déléguer, et la description
  de `consult_agents` dit quel spécialiste détient quel calculateur.
- Les **spécialistes tournent sur un modèle moins cher** quand on en a choisi
  un : le sélecteur « Modèle des spécialistes » d'une conversation avec
  l'agent général (`chats.council_model`), à défaut `council_model` de
  `providers.yaml`, à défaut le modèle de la conversation. Le provider est
  celui de ce modèle, pas forcément celui du modèle principal. La collecte
  (outils et résumés) va sur ce modèle, la synthèse reste sur le modèle
  principal. Chaque appel porte son modèle (`usage.model`, écrit par
  `loop.Turn.model`) et `service.Recorder` le facture avec les prix de ce
  modèle-là ; le coût rendu par le fournisseur l'emporte sur les prix du
  fichier. Le navigateur ne reçoit que `price_level` (0 gratuit, 1 à 3 par
  rapport au plus cher du fichier), jamais les prix.

Ce modèle convient tant qu'un tour tient dans une requête HTTP (≤ 4 min) :
l'API est sans état, on ajoute des réplicas `api` derrière Caddy.

### Ce qui change quand ça ne tient plus

1. **Tâches longues** (dossier complet sur 20 annonces, agent général) :
   `POST /api/v1/agents/{id}/runs` met la question en file (table
   `agent_runs`), et `arpent-worker` y répond dans une nouvelle conversation
   (`assistant/runs.py`). La file est la base elle-même : un `UPDATE …
   WHERE status = 'queued'` attribue un run à un seul worker, sous SQLite
   comme sous Postgres. Un run interrompu finit en erreur, sans être rejoué :
   il a pu dépenser des recherches payantes.
   Une **planification** (« chaque lundi, refais le point ») est une question
   à jours et heure fixes (`agent_schedules`, `assistant/schedules.py`). À
   chaque passage, le worker transforme l'occurrence due en run ordinaire :
   `UPDATE … WHERE next_run_at = …` avance la planification dans la même
   transaction que le run, donc une occurrence ne donne qu'un run, même à
   deux workers ou après un redémarrage. Pas de rattrapage après une panne ;
   quota du mois et file appliqués comme à une question posée à la main.
   Une occurrence cherche ce qui est **nouveau** depuis la précédente
   (`service.Routine`) : pour un admin, BrightData configuré, l'agent reçoit
   `search` en direct (même l'Agent général) avec la consigne de chercher les
   annonces neuves ; sinon `search_cache` limité aux annonces vues depuis
   (`seen_days`). Les 3 premières annonces montrées et apparues depuis
   deviennent des notifications « Sélection IA » (`runs.notify_picks`).
2. **Plusieurs workers** : les runs et les planifications se répartissent déjà
   seuls. Les alertes et la sauvegarde, elles, devront prendre un verrou
   (consultatif Postgres) avant un second worker.
3. **MCP** : il porte le coût réel (navigateur, BrightData). Le garder comme
   service à part, avec ses limites mémoire/CPU, et le multiplier avant l'API.
   Le plafond BrightData (`budget.py`) est déjà tenu en base, par jour, pour
   tous les processus qui partagent `/data` ; sur plusieurs machines il
   faudra le porter sur Postgres.
4. **LLM locaux** : `--profile ollama` sur la même machine suffit pour
   tester ; en production, Ollama/vLLM sur un hôte GPU séparé, référencé dans
   `providers.yaml` par son `baseURL`. Le site ne change pas.
5. **Isolation** : un agent n'exécute jamais de code. S'il le fallait un jour
   (analyse de fichiers joints), ce serait dans un conteneur éphémère sans
   réseau, lancé par le worker — pas dans `api`.

### Le contexte : ce que coûte un agent

Le coût d'un agent est surtout l'entrée re-payée : à chaque appel au modèle,
toute la conversation est renvoyée. Trois mesures, à la manière de « texte sur
disque + grep » plutôt que « tout le PDF dans le contexte » :

- **cache de prompt** (Anthropic) : règles, mémoire et tours précédents sont
  relus depuis le cache, à 0,1× le prix d'entrée, et 0,05× sur Opus 5.5 et
  Sonnet 5.5 (`providers.yaml`, `cache_read_in`) ; `providers/anthropic.py` pose
  les points de rupture. Chaque appel est facturé à son prix dans la table
  `usage`, par agent et par run (`scripts/mesure_cache.py` mesure le gain) ;
- **résultats d'outils compactés** : un résultat long d'un tour précédent est
  remplacé par un résumé de quelques lignes, et `read_result` en retrouve un
  passage par mots-clés (`assistant/compact.py`) ;
- **documents** : seul le début d'un document joint entre au tour où il est
  joint ; ensuite, sa référence. Les documents en mémoire n'entrent que par
  leur catalogue (nom, catégorie, note, pages, lignes) ; leur texte se
  cherche avec `grep_documents` et se lit avec `read_document`. Le profil
  de la personne (`assistant/profile.py`, quelques lignes) les précède,
  cadré comme donnée lui aussi.

Pas de conteneur par agent pour cela : l'économie vient de ce qui entre dans
le contexte, pas de l'isolation. Un conteneur sans réseau ne se justifie que
le jour où un agent exécute du code (shell, Python) sur les documents.

Ordre conseillé : (1) avec Postgres obligatoire pour les runs, puis (2) ; le
reste seulement sur mesure de charge.

## Découpage conseillé pour Docker ou des services séparés

1. Construire une image **MCP/indexeur** avec le navigateur seulement si le
   transport local est utilisé. Monter le volume SQLite en écriture.
2. Construire une image **web** avec `arpent-web`, les fichiers statiques inclus
   dans la roue, SQLite en lecture et DVF en lecture. Garder l'écoute interne
   derrière un proxy authentifiant si elle sort de la machine.
3. Conserver le constructeur **DVF** comme tâche batch distincte et publier
   une base complète de façon atomique, après validation des extensions.
4. Avant une exploitation multi-utilisateur, extraire les outils de `server.py`
   par domaine (`scraping`, `analyse`, `données ouvertes`) et les écritures de
   `store.py` par dépôt, tout en maintenant les contrats MCP et les migrations
   SQL dans des tests d'intégration. Mesurer les requêtes DuckDB avant de
   multiplier ses connexions.

La branche actuelle prépare ces frontières et corrige le packaging web. Elle
ne crée pas de Compose de production car le stockage partagé, le proxy
d'authentification et les certificats BrightData dépendent du déploiement choisi.
