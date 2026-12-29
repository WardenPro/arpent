# Architecture et guide du contributeur

## Vue d'ensemble

```text
Sites ─► adapters/ ─► MCP ou indexeur ─► store.py ─► listings.db (SQLite)
                                                         │
Sources ouvertes ─► arpent-init ─► dvf.duckdb ─────► duck.py
                                                         ├─► tools/cache_search.py ─► API et MCP
                                                         └─► web/data.py ─► carte historique

Navigateur ─► API ─┬─► assistant/ ─► MCP et fournisseurs de modèles
                   └─► base applicative ◄─ worker (alertes, agents, planifications)
```

L’explorateur et l’outil MCP `search_cache` lisent les annonces sans lancer de
collecte. La carte du site et les alertes réutilisent les filtres SQL de
`tools/cache_search.py`. Le cache de réponses à durée limitée (`cache.py`)
est distinct du stockage des annonces et de leur historique (`store.py`).

Une recherche par mots-clés ne relit pas le texte de toutes les annonces :
`wordindex.py` tient, dans `listings.db.words` à côté de `listings.db`, un
index plein texte (FTS5) des mots de chacune. Trois déclencheurs SQL de
`listings.db` notent dans `word_stale` toute annonce écrite, modifiée ou
supprimée, quel que soit le programme ; `store.upsert_listings` puis le worker
indexent ces annonces. La recherche lit l'index avec `sqlite3` en lecture
seule, passe les identifiants trouvés à DuckDB, et laisse le motif de
`tools/keywords.py` décider pour ce que l'index ne tranche pas : un groupe de
mots (l'index dit qu'ils sont proches, le motif vérifie l'ordre) et les
annonces pas encore indexées. Sans index, ou avec un index en retard, le motif
lit tous les textes, comme avant.

## Où travailler

| Besoin | Emplacement | Responsabilité |
| --- | --- | --- |
| Ajouter un site | `arpent/adapters/` et `schemas.py` | Convertir une page en modèle d'annonce commun. |
| Changer un transport | `browser.py`, `brd.py`, `proxy_client.py` | Réseau, navigateur, TLS et coût ; ne pas y calculer les scores. |
| Changer un outil MCP | `server.py` | Validation et orchestration des fonctions métier. |
| Changer le classement | `scoring.py`, `hedonic.py`, `market.py` | Modèles réutilisés par MCP et carte. |
| Changer le prix d'offre conseillé | `offer.py`, `tools/listing_offer.py` | Calcul pur et ses hypothèses nommées ; lecture de l'annonce et de ses ventes. |
| Adapter les scores à la carte | `web/ranking.py` | Cohortes et champs JSON de présentation. |
| Changer les lectures de la carte | `web/data.py` et `duck.py` | SQL de lecture et connexion DuckDB. |
| Changer la carte historique | `web/app.py`, `web/static/` | Routes Starlette et interface servie sur `/legacy`. |
| Changer la recherche dans le cache | `tools/cache_search.py`, `tools/keywords.py` | Une seule fonction derrière l'outil MCP `search_cache` et `GET /api/v1/listings`. |
| Changer la recherche par mots-clés | `tools/keywords.py`, `wordindex.py` | Le motif de `keywords.pattern` définit ce qu'un mot-clé trouve ; l'index des mots (`listings.db.words`) choisit les annonces dont le texte est relu. `tests/test_keyword_index.py` compare les deux chemins. |
| Changer le site web (API) | `api/main.py`, `api/routers/`, `api/spa.py` | Routes `/api/v1/*`, sondes, service de la SPA. |
| Changer le site web (front) | `frontend/src/` | React + Vite + TS ; `npm run build` écrit dans `api/static/`. |
| Changer les écritures | `search_index.py`, `store.py`, `indexer/` | Champs communs au MCP et à l’indexeur, historique des prix et retraits. |
| Changer la gestion des comptes | `appdb/`, `api/auth.py`, `api/routers/` | Sessions, permissions, quotas, dépenses et migrations de la base applicative. |
| Changer les réponses des agents | `assistant/turns.py`, `assistant/runs.py`, `assistant/service.py` | Suivi SSE, file de questions et exécution commune. |
| Changer les traitements périodiques | `worker/`, `assistant/schedules.py`, `bootstrap.py`, `backup.py` | Alertes, échéances, renouvellement des données et sauvegardes. |
| Changer quand `search` repaie une zone | `freshness.py` | Zones lues, fenêtre de fraîcheur, un bail par zone. |

`web/data.py` conserve quelques réexports de `web/ranking.py` pour les
consommateurs existants ; les nouveaux appels doivent importer `ranking`
directement. La logique de notation reste dans `scoring.py` et `hedonic.py`.

## Entrées et données

- **MCP** — `python -m arpent.server`, `arpent-mcp` ou `run_mcp.sh`
  utilisent `stdio` par défaut. L’assistant se connecte au service
  `arpent-mcp --http` à l’adresse `ARPENT_MCP_URL`.
- **[Site web](PLAN-WEB.md)** — `python -m arpent.api` ou `arpent-api` écoute sur
  `127.0.0.1:8003` par défaut et sert aussi la carte sur `/legacy`.
- **Carte historique** — `python -m arpent.web`, `arpent-web` ou `ops/map.sh`
  sert la carte seule sur `127.0.0.1:8002` par défaut.
- **Indexeur** — `python -m arpent.indexer` ou `ops/index.sh` écrit dans
  SQLite et peut consommer des crédits BrightData.
- **Traitements de fond** — `arpent-worker` lance aussi `arpent-init` dans un
  processus séparé. Les scripts de `docker/dvf/` travaillent sur une copie de
  `dvf.duckdb` avant son remplacement. `arpent-init --status` affiche l’âge des données.

Les processus partagent les chemins `ARPENT_CACHE_DB` (annonces) et
`DVF_DB_PATH` (référentiels). L’API et le worker partagent aussi la base
applicative (`ARPENT_APP_DB_URL`, fichier SQLite `app.db` par défaut ou
PostgreSQL). Elle contient notamment les comptes, les conversations et les
recherches sauvegardées. Voir le [guide d’exploitation](EXPLOITATION.md)
pour la sauvegarde des bases et des documents.

`python -m arpent.indexer` charge le fichier `.env` avant d’importer les
modules qui lisent le chemin du cache, les tarifs et les paramètres de
collecte. Les valeurs non vides exportées dans le terminal restent prioritaires.
`BRD_PROXY_CA_BUNDLE` désigne le certificat de l’autorité du proxy si celui-ci
intercepte HTTPS. Garder la vérification TLS activée.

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
| `api`    | `arpent-api`        | site, API, boucle des agents (SSE)           | un seul processus par défaut ; plusieurs avec Redis (`ARPENT_REDIS_URL`, voir « État en mémoire de l'API ») |
| `mcp`    | `arpent-mcp --http` | les outils, seul processus qui scrape        | oui, derrière un jeton |
| `worker` | `arpent-worker`     | alertes, relecture des prix (par le MCP), sauvegardes, runs d'agents | un seul pour les alertes ; les runs se partagent |

### Où tournent les agents aujourd'hui

```
navigateur ◄── SSE ── turns.Turns ─┐
                                   ├─► service.answer ─► loop.run ─┬─► modèle (providers.yaml)
worker ────────────── runs.execute ┘                               ├─► outils MCP via HTTP
                                                                   └─► Council.consult
```

- Chaque **agent** a une ligne dans `agents`. Ses instructions, son modèle et
  ses outils configurent la boucle de réponse (`assistant/loop.py`).
- **Accès aux outils** — Le serveur applique `mcp_bridge.ToolPolicy`. Les
  outils payants exigent un compte administrateur et un service BrightData
  configuré (`service.paid_allowed`). Le modèle ne peut pas s’accorder ces droits.
- **Délégation** — L’agent général utilise `consult_agents` pour réunir
  jusqu’à trois spécialistes par consultation, au plus deux fois par question.
  `assistant/council.py` limite leurs appels et leur durée. Les spécialistes
  consultés n’ont jamais accès aux outils payants. Le serveur note qui a été
  consulté, sur quelle question et avec quels outils ; le chat l’affiche sous
  la réponse (`meta.tools[].consulted`, `ConsultedAgents.tsx`).
- **Pas de chiffre sans source** — Tant qu’aucun spécialiste n’a répondu, le
  texte de l’agent général est retenu jusqu’à la fin de chaque réponse, et ses
  montants et pourcentages sont comparés à la conversation et aux résultats
  d’outils (`assistant/figures.py`). Une réponse qui en contient d’autres
  repart au modèle, deux fois au plus, puis sort avec la mention « Chiffres non
  vérifiés ». Une fois un spécialiste consulté, les chiffres ajoutés par
  l’agent général ne sont plus comparés ; ceux d’un graphique ne le sont
  jamais.
- **Agent par défaut** — `POST /api/v1/chats` sans `agent_id` ouvre la
  conversation avec l’agent général. `"agent_id": null` choisit l’assistant
  seul : tous les outils du compte, aucun spécialiste, aucun contrôle des
  chiffres. Les conversations sans agent d’avant ce choix le gardent.
- **Modèle des spécialistes** — Le choix de la conversation
  (`chats.council_model`) prime sur `council_model` dans `providers.yaml`.
  À défaut, les spécialistes utilisent le modèle principal, qui assure
  aussi la synthèse. `service.Recorder` enregistre chaque appel dans
  `usage` avec son modèle et son coût. Le montant indiqué par le fournisseur
  prime sur le tarif configuré.

### Conversations et tâches de fond

L’API garde une tâche par conversation active. Le flux SSE suit la réponse sans
la porter : fermer la page, la recharger ou perdre le réseau laisse la tâche en
cours. Les messages sont enregistrés à la fin de chaque étape ; ce que l’étape en
cours a déjà écrit n’est qu’en mémoire (`turns.Live`). Une page qui revient le
retrouve par `GET /api/v1/chats/{id}/stream` : la question, tout ce que la réponse
a dit jusque-là, puis la suite en direct (204 quand rien ne s’écrit). La page s’y
raccroche seule après une coupure (`useChatStream.ts`), et tient la connexion pour
morte après 40 s sans rien recevoir (l’API envoie un signe de vie toutes les 15 s).
Avec plusieurs processus, celui qui écrit la réponse la recopie dans un flux Redis
(`assistant/relay.py`) : la requête de reprise, arrivée sur un autre processus, y lit
la même suite d'événements. Sans Redis, ou s'il ne répond pas, elle reçoit 204 et la
page relit la conversation toutes les 3 s.
Une réponse en cours note sa présence toutes les 10 s (`agent_runs.alive_at`). Sans
signe depuis 60 s, son processus est mort : `runs.sweep` la déclare en erreur et la
conversation le dit. À l’arrêt de l’API, les réponses en cours sont closes avec ce
qu’elles ont déjà écrit. `CHAT_BUDGET_S` accorde 10 minutes aux outils, puis
`ANSWER_MARGIN_S` réserve 2 minutes à la réponse. Une demande d’arrêt marque
le tour `stopped` en base et conserve ce qui a déjà été écrit.
Une conversation n’a qu’une réponse en cours à la fois, et c’est la base qui le
garantit : un index unique partiel (`uq_agent_runs_chat_pending`) y refuse une
seconde exécution en file ou en cours. Deux envois simultanés, même reçus par deux
processus de l’API, n’en démarrent donc qu’une ; l’autre reçoit le 409 habituel.
Les questions d’une personne se comptent une à la fois : qui en ajoute une (un
message, une question en arrière-plan, l’occurrence d’une planification) tient
d’abord la ligne de la personne en base (`quota.held`), compte, puis écrit. Des
demandes arrivées au même instant, dans l’API ou le worker, ne passent donc ni le
quota de questions ni le plafond de 5 questions en attente ; le coût et les tokens
du mois, connus seulement après la réponse, peuvent toujours finir un peu au-dessus.

1. **Questions en arrière-plan** — `POST /api/v1/agents/{agent_id}/runs` met
   la question en file dans `agent_runs`. Le worker y répond dans une nouvelle
   conversation. Sous SQLite et PostgreSQL, un `UPDATE … WHERE status = 'queued'`
   réserve la question à un seul worker. Une tâche abandonnée par un worker
   est déclarée en erreur après 60 s sans signe de vie. Elle a pu consommer
   des crédits, donc elle ne redémarre jamais automatiquement.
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
2. **Concurrence** — Sans Redis, les limites de débit des connexions et du
   chat sont locales au processus, et `arpent-api` refuse plus d'un worker
   (`--workers`, `WEB_CONCURRENCY`). Avec `ARPENT_REDIS_URL`, elles se comptent
   dans Redis et plusieurs processus sont admis : voir « État en mémoire de
   l'API » plus bas. Les questions et les planifications peuvent être réparties
   entre plusieurs workers, mais les alertes et la sauvegarde nécessitent
   une instance unique.
3. **Plafond BrightData** — `budget.py` consulte les dépenses estimées du
   jour UTC dans `listings.db`. Le MCP et l’indexeur doivent partager ce
   fichier pour que `BRD_MAX_USD_PER_DAY` s’applique à leur consommation cumulée.
4. **Modèles locaux** — Le profil Compose `--profile ollama` permet un essai
   sur la même machine. Pour un serveur de modèles distant, indiquer son
   adresse dans le champ `baseURL` du fournisseur dans `providers.yaml`.

### État en mémoire de l'API

Ce que le processus `arpent-api` garde pour lui, et ce qu'il en advient quand
il y en a plusieurs. « Redis » veut dire : partagé dès que `ARPENT_REDIS_URL`
est défini (`redis_store.py`), en mémoire du processus sinon, comme avant.
Les réglages et le comportement en cas de panne sont dans le
[guide d'exploitation](EXPLOITATION.md#plusieurs-processus--arpent_redis_url).

| État | Où il vit | Plusieurs processus |
|---|---|---|
| Sessions, jetons anti-CSRF, liens d'invitation et de réinitialisation | base applicative (`appdb/accounts.py`) | déjà partagé |
| Connexion d'office de la démo (`e2e/autologin.py`, `--auto-login`) | une session ordinaire en base ; son jeton en mémoire de la démo | sans objet : la démo (`e2e/server.py`) est un seul processus, sans Redis, et n'est jamais montée dans le site |
| Limites de débit, connexions ratées (`api/ratelimit.py`) | Redis | **partagé** : compter et décider sont un seul script atomique sur l'horloge de Redis (un verrou en mémoire), appelé avant le travail protégé, si bien que des demandes simultanées ne passent pas ensemble une limite qu'aucune n'a encore atteinte. Redis en panne : refus (503), jamais de repli en mémoire |
| Réponse de l'assistant en cours, flux SSE et reprise après rechargement (`assistant/turns.py`) | la tâche et son journal dans le processus qui répond ; copie dans un flux Redis (`assistant/relay.py`) | **partagé** en lecture : un autre processus suit la copie. L'arrêt demandé passait déjà par la base (`agent_runs.status`) |
| Une seule réponse à la fois par conversation (`turns.begin`) | base applicative | déjà partagé. Lecture puis écriture : deux envois au même instant dans la même conversation peuvent se croiser, avec un processus comme avec plusieurs ; un index unique partiel sur `agent_runs(chat_id)` pour les réponses en cours le fermerait |
| File des tâches et planifications (`agent_runs`, `agent_schedules`) | base applicative, réservation par `UPDATE … WHERE` | déjà partagé |
| Cache de réponses des outils (`cache.py`, serveur MCP) | mémoire du processus, puis `kv_cache` de `listings.db` ou Redis | **partagé** pour le niveau durable |
| « Single-flight » du même cache | processus | **par processus** : deux requêtes identiques au même instant sur deux processus calculent deux fois. Sans gravité : les recherches payantes ont leur verrou par zone dans `listings.db` (`freshness.area_lease`). Pour l'avoir entre processus : un verrou Redis (`SET NX PX`) autour du calcul |
| Cache des environs (`tools/environs.py`) | processus, jamais persisté | par processus : une réponse recalculée de plus, rien de faux |
| Compteurs `/metrics` (`api/metrics.py`) | Redis (hash `arpent:metrics`), versés au plus 5 s après une requête | **partagé** ; `arpent_process_start_time_seconds` reste celui du processus interrogé |
| Agents fournis déjà synchronisés (`agents._synced`) | processus (mémo d'une écriture idempotente) | **réglé** : synchronisés une fois avant le lancement des workers, et une insertion concurrente est tolérée |
| Extractions de PDF simultanées (`documents/store.py`) | sémaphore du processus et fichiers verrous du dossier temporaire | **réglé** : deux à la fois sur la machine |
| Cache des photos (`api/images.py`) | fichiers de `ARPENT_IMAGE_CACHE` | **réglé** : écriture atomique, un autre processus ne lit jamais une photo à moitié écrite |
| Identifiants BrightData déchiffrés (`brd_secrets.py`) | processus, relus quand le fichier change | déjà sûr |
| Connexion DuckDB (`duck.py`), configuration de l'assistant (`app.state`) | processus, en lecture seule | une par processus, rien à partager |

**Ce qui empêche encore plusieurs machines** (plusieurs processus sur une
machine n'en souffrent pas) :

- `listings.db` (SQLite), `dvf.duckdb`, les documents, le cache des photos et
  le fichier chiffré des identifiants BrightData sont des fichiers locaux : il
  faudrait un volume partagé qui tienne les verrous de fichiers, ou sortir
  les annonces de SQLite ;
- les extractions de PDF sont comptées par machine, ce qui est la bonne unité
  (la mémoire est celle de la machine) ;
- la base applicative en SQLite supporte mal de nombreux processus qui
  écrivent : passer à Postgres (`--profile postgres`) ;
- le worker des alertes et des sauvegardes doit rester unique.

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

**Confidentialité des journaux** — La trace de diagnostic de l’assistant
est active par défaut. Elle peut inclure des extraits de questions, de
réponses et de résultats d’outils. Définir `ARPENT_ASSISTANT_TRACE=0` pour
l’API et le worker afin de la désactiver.
