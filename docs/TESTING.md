# Batterie de tests

Ce document fait correspondre chaque catégorie de la grille de référence
(« Pre-production / Testing in production ») à un outil concret, à l'endroit où
il tourne et au lot du [plan web](PLAN-WEB.md) qui l'apporte. Un test n'est
marqué ✅ que s'il tourne vraiment en CI ; les autres indiquent leur lot.

## Lancer en local

Une seule commande rejoue les contrôles requis de la CI, avec les mêmes commandes
et les mêmes options : `python scripts/verify.py`. Chaque job requis de
`.github/workflows/ci.yml` prépare sa machine (Python, Node, dépendances, service
Postgres, navigateur, artefact du front) puis lance `python scripts/verify.py <son id>`.
À lancer avec l'interpréteur du projet, dans Coder (`projet run "…"`) :

```bash
.venv/bin/python scripts/verify.py                   # toutes les étapes, dans l'ordre ; arrêt au premier échec
.venv/bin/python scripts/verify.py lint-py test-py   # seulement celles-là (toujours dans l'ordre ci-dessous)
.venv/bin/python scripts/verify.py --skip security --skip lint-workflows
.venv/bin/python scripts/verify.py --list            # les étapes et ce que chacune demande
# Les propriétés hypothesis seules, au budget de la nuit (20 fois celui de la PR)
.venv/bin/python -m pytest tests -m hypothesis --ignore=tests/test_api_fuzz.py --hypothesis-profile=nightly
```

| Étape | Job requis (contrôle sur `main`) | Ce qu'elle lance | Ce qu'elle demande |
|---|---|---|---|
| `lint-py` | Lint & static analysis (Python) | Ruff sur le dépôt, mypy et Bandit sur [`WEB_PACKAGES`](../scripts/verify.py) | les dépendances de `requirements-dev.lock` |
| `test-py` | Tests (Python 3.11 / 3.12 / 3.13) | pytest + couverture, planchers 60 % global et 90 % sur les paquets web, couverture dans le résumé du run | idem ; en local, la seule version de Python de l'interpréteur |
| `test-front` | Front (lint, types, tests, build) | `gen:api` puis `git diff --exit-code` sur `src/api/schema.d.ts`, Prettier, ESLint, tsc, Vitest + couverture, build | Node 22, `npm ci` dans `frontend/`, git |
| `build` | Wheel + smoke | le wheel embarque les deux interfaces ; installé dans un venv neuf, `arpent-api` démarre sur un port libre, avec un dossier personnel neuf, et répond aux sondes HTTP | le front construit par `test-front`, le réseau (pip) |
| `integration` | Integration (Postgres) | tests de la base sur Postgres, migrations jusqu'à `head`, `alembic check` ; puis, sur un vrai Redis, les tests du magasin partagé de plusieurs processus (`-k realredis` : limites, cache, reprise du chat, compteurs, deux vrais `arpent-api`) | `ARPENT_TEST_POSTGRES_URL` vers une base Postgres 16 vide et jetable, `ARPENT_TEST_REDIS_URL` vers un Redis jetable (les clés `arpent:*` de sa base y sont effacées) |
| `e2e` | E2E (Playwright, axe, visuel) | Playwright contre `e2e/server.py`, lancé par ce même interpréteur sur un port libre (`E2E_PORT`, pour ne jamais réutiliser le serveur de démo d'une autre copie), `--update-snapshots=none`, 2 navigateurs à la fois comme sur un runner GitHub (laissé libre, Playwright en ouvre 28 dans l'espace Coder et la base du serveur de démo sature) | le front construit, `npm ci`, Chromium (`npx playwright install --with-deps chromium` ou `PW_CHROMIUM_PATH`) |
| `security` | Security audits | pip-audit sur les deux verrous, `npm audit --audit-level=high`, gitleaks sur l'historique | Docker, le réseau, un clone complet (pas un worktree git : gitleaks ne verrait pas l'historique) |
| `lint-workflows` | Lint workflows | actionlint, hadolint | Docker |

- **Un outil absent fait échouer l'étape**, avec la raison (Docker, la variable
  `ARPENT_TEST_POSTGRES_URL`, `ARPENT_TEST_REDIS_URL`, Chromium, `node_modules`, le front pas construit…) :
  aucune étape n'est sautée en silence.
- **`--skip <étape>`** (répétable) l'écarte explicitement : le résumé l'affiche
  `NOT RUN` et la dernière ligne dit `passed, but NOT RUN: …` au lieu de
  `all passed`. L'espace Coder n'a pas Docker : `security` et `lint-workflows`
  s'y passent avec `--skip` et se lancent sur le PC quand Docker Desktop tourne.
- **L'espace Coder** est construit depuis `.devcontainer/coder/` (Ubuntu 24.04
  comme les runners, Python 3.12, Node 22, bibliothèques système de Chromium),
  que `projet` lit avant `.devcontainer/devcontainer.json`. Les dépendances du
  projet s'installent dans chaque copie, une fois :
  `projet run "python3 -m venv .venv && .venv/bin/pip install -q -r requirements-dev.lock && .venv/bin/pip install -q --no-deps -e . && cd frontend && npm ci && npx playwright install chromium"`.
- **Les installations restent dans le YAML de la CI** : `pip install -r
  requirements-dev.lock && pip install -e . --no-deps`, `npm ci` dans `frontend/`,
  `npx playwright install --with-deps chromium`.
- `test-front` compare le client régénéré à la copie indexée par git : un
  `schema.d.ts` modifié mais pas encore committé le fait échouer en local.
- La CI exporte `CI=true`, que Playwright et Vitest lisent (`test.only` refusé,
  une reprise par test en échec, serveur de démo jamais réutilisé) : `CI=1` devant
  la commande reproduit ce comportement.
- Postgres et Redis jetables pour `integration`, avec les images de la CI :

  ```bash
  docker run --rm -d --name arpent-pg -p 5432:5432 -e POSTGRES_USER=arpent -e POSTGRES_PASSWORD=arpent -e POSTGRES_DB=arpent_test postgres:16@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a
  docker run --rm -d --name arpent-redis -p 6379:6379 redis:7-alpine@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe
  ARPENT_TEST_POSTGRES_URL=postgresql+psycopg://arpent:arpent@127.0.0.1:5432/arpent_test ARPENT_TEST_REDIS_URL=redis://127.0.0.1:6379/15 .venv/bin/python scripts/verify.py integration
  ```

  Sans Docker, un `redis-server` local fait l'affaire
  (`redis-server --port 6390 --save "" --appendonly no`). Les mêmes tests
  tournent partout ailleurs sur `fakeredis`, sans serveur : un test qui prend
  la fixture `shared_store` (`tests/conftest.py`) a deux variantes,
  `fakeredis` et `realredis`, la seconde ignorée sans `ARPENT_TEST_REDIS_URL`.
  Lancer seulement les tests Redis :
  `ARPENT_TEST_REDIS_URL=redis://127.0.0.1:6379/15 .venv/bin/python -m pytest tests -k realredis`.

Les étapes sont tenues alignées sur la CI par `tests/test_verify.py` : chaque étape
est lancée par le job requis du même id, sous le nom de contrôle attendu, et aucun
job n'appelle `verify.py` pour une étape qui n'existe pas. Le même fichier vérifie,
sans les lancer, que les commandes de chaque étape visent un outil installé, un
script de `package.json` et des fichiers qui existent.

Autres commandes du front, hors CI :

```bash
cd frontend
npm run e2e                          # build + scénarios + axe + captures visuelles
npm run gen:api                      # régénère le client TS depuis l'OpenAPI figée
npm run screenshots                  # refait les images du README (docs/images/)
```

Les images du README sont prises par `e2e/screenshots/readme.spec.ts`, sur un
serveur de démo neuf qui ne sert qu'à elles. Le workflow manuel
*README screenshots* les refait sur un runner GitHub, où les fonds de carte se
chargent ; l'artefact `screenshots` contient les fichiers à committer.

Les scénarios, eux, ne sortent jamais du serveur de démo : chaque spec importe
`test` et `expect` de `e2e/base.ts`, pas de `@playwright/test`. Sa fixture
automatique coupe toute requête vers un autre hôte, dans chaque contexte du
navigateur. Les fonds de carte (OpenFreeMap, Esri) sont coupés en silence, et
les cartes se dessinent sur leur fond uni ; tout autre hôte fait échouer le
test qui l'a appelé, avec l'URL en cause.

### Refaire les captures de référence

Les références de `visual.spec.ts` (`frontend/e2e/__snapshots__/`) sont rendues
sur le runner GitHub : le poste local et l'espace Coder rendent les polices
autrement. Après un changement visuel voulu, le job E2E échoue sur l'écart, et
son rapport (artefact `playwright-report`) montre l'attendu, l'obtenu et la
différence. Pour mettre les références à jour, lancer le workflow manuel
*Visual snapshots* (`.github/workflows/visual-snapshots.yml`) sur la branche :

```bash
gh api -X POST repos/WardenPro/arpent/actions/workflows/visual-snapshots.yml/dispatches -f ref=<branche>
```

Il prépare la machine comme le job E2E, lance `visual.spec.ts` seul en
`--update-snapshots=changed` (seules les captures hors tolérance, ou
manquantes, sont réécrites), puis committe les PNG modifiés et les pousse sur
cette même branche. Rien à télécharger : aucun artefact n'entre en jeu. Sans
écart, il ne committe rien ; sur `main`, protégée, il refuse de tourner.

- `gh api` lit le workflow sur la branche par défaut : il doit donc être sur
  `main` pour être lancé, et c'est la version de la branche visée qui tourne.
- Récupérer le commit avant de continuer : `git pull` sur la branche.
- **La CI est relancée par le workflow lui-même.** Un push fait avec le
  `GITHUB_TOKEN` ne déclenche aucun workflow ; après son push, le workflow
  lance donc `ci.yml` sur la branche (`workflow_dispatch`, le seul événement
  que ce jeton peut déclencher). Les contrôles de ce run s'attachent au
  nouveau sommet de la branche, donc aux contrôles requis de la PR. Les jobs de
  mutation du diff, réservés aux `pull_request`, n'en font pas partie : ils
  tourneront au prochain commit poussé sur la PR. Sans capture modifiée, rien
  n'est poussé et la CI n'est pas relancée.
- Le `ci.yml` lu est celui de la branche : une branche partie de `main` avant
  l'ajout de son déclencheur `workflow_dispatch` doit d'abord reprendre `main`,
  sinon les captures sont poussées mais le lancement de la CI échoue, et le
  run le dit.
- Relire les nouvelles images dans le diff de la PR avant de fusionner : le
  workflow enregistre ce que le site rend, voulu ou non.

`e2e/server.py` construit à chaque lancement un petit monde déterministe
(`e2e/demo_world.py` : La Ciotat, Boulogne-Billancourt, Paris 15e, Nancy,
ventes DVF et 64 annonces avec photos générées) et sert l'API réelle dessus.
Pratique aussi pour regarder le site sans données :
`.venv/bin/python e2e/server.py --port 8010`.

```bash
# Le site complet (API + SPA + carte historique sur /legacy)
.venv/bin/arpent-api      # http://127.0.0.1:8003
```

En développement, `cd frontend && npm run dev` sert la SPA avec rechargement à
chaud et relaie `/api`, `/legacy` et `/static` vers `arpent-api`.

### Mutation des lignes modifiées

Avant de dire qu'un changement est fini, ses lignes sont mutées : chaque mutant
qui survit sur une ligne modifiée est tué par un nouveau test ou, s'il est
équivalent (même comportement pour toute entrée), justifié dans le code (voir
« Justifier un mutant équivalent »). Le seuil reste 100 % : seul un survivant
non justifié fait échouer. mutmut ne
tourne que sous Linux : sur le PC, passer par Coder, depuis le dossier du
travail (le travail non committé est envoyé aussi).

```bash
projet run ".venv/bin/python scripts/mutate_diff.py"      # Python (arpent/)
projet run "cd frontend && npm run mutate:diff"           # front (frontend/src)
```

La base est par défaut `git merge-base HEAD origin/main` (`git fetch origin`
d'abord) ; `--base <ref>` (Python) ou `npm run mutate:diff -- <ref>` (front)
en donne une autre. Le diff couvre le travail committé, non committé et les
fichiers non suivis.

- Python : `scripts/mutate_diff.py` passe à mutmut les seules fonctions de
  `arpent/` qui contiennent une ligne modifiée (hors tests, `migrations/` et
  `__main__.py`), et n'y fait tourner que les mutants dont le code muté
  touche une ligne du diff : un mutant d'une ligne inchangée ne pourrait
  faire échouer personne, et une longue fonction modifiée sur deux lignes en
  compte des centaines. Il ne garde que les survivants dont la ligne mutée est
  dans le diff, affichés avec `mutmut show`. Sa configuration se pose sur
  `[tool.mutmut]` (celle de la nuit) sans la changer, et il travaille dans
  `mutants-diff/`, vidé à chaque lancement. Il commence par passer la suite
  (hors fuzz schemathesis et benchmarks) pour savoir quels tests couvrent
  quelles fonctions, sur tous les CPU (pytest-xdist), puis repasse les tests
  des mutants sans mutation, dans le processus même dont chaque mutant est une
  copie : une suite cassée à cet endroit compterait tous les mutants comme
  tués, ce second passage ne se saute donc pas. Ces deux passages prennent
  l'essentiel du temps pour une fonction modifiée. Il lance deux workers
  mutmut par CPU (`--max-children` en donne un autre nombre) : un mutant bloqué
  garde son worker, sans CPU, jusqu'à son délai, et les autres occupent les CPU
  pendant ce temps. mutmut ne mute ni le code
  hors fonction ni les fonctions décorées (hors `@staticmethod` et
  `@classmethod`) : ces lignes sont listées, sans échec. `--time-limit <min>`
  borne la commande (la CI passe 30 pour un job de 35) : à la limite, mutmut
  est arrêté comme par Ctrl-C, et le résumé donne les survivants parmi les
  mutants testés et le nombre de ceux qui ne l'ont pas été. La commande échoue
  alors : les lignes de ces derniers ne sont pas vérifiées.
- Python, un mutant qui bloque (verrou jamais rendu, attente sans fin) est
  arrêté au délai, compté comme détecté (sans échec, comme un dépassement de
  délai de mutmut) et nommé dans le résumé, avec son diff. Le délai de mutmut
  seul ne suffit pas (15 fois la durée des tests qui couvrent la fonction, soit
  parfois plus que le job), et `faulthandler_timeout` de pytest est annulé dès
  qu'un test échoue : le teardown qui suit, ou la fin de session après `-x`,
  n'avaient aucune limite. Le processus de chaque mutant se surveille donc
  lui-même (`HangGuard`) : sans phase de test terminée (setup, call, teardown)
  pendant `HANG_LIMIT` (54 s), il sort en « timeout ». La règle vaut pour tout
  module. Elle a besoin du GIL : un test qui le garde (regex qui s'emballe) est
  tué par `faulthandler_timeout` (`TEST_LIMIT`, 60 s), sans être nommé ; après
  un échec, il ne reste pour lui que le délai de mutmut. La sortie forcée ne
  vaut que pour les mutants : sur la suite propre (statistiques, puis « clean
  tests »), un test de plus de 60 s n'est qu'affiché, et un blocage réel relève
  de `--time-limit`.
- Front : `npm run mutate:diff` passe à StrykerJS (`stryker.config.mjs`, runner
  Vitest) les plages modifiées de `src/**/*.{ts,tsx}` hors tests, aides de test,
  `.d.ts` et `main.tsx` (`scripts/changed-ranges.mjs`) ; tout mutant non
  détecté (survivant ou sans couverture) fait échouer la commande.

En CI, une grande PR est coupée en lots, une machine par lot. Le job
`mutation-plan`, qui n'installe rien, en fixe le nombre d'après les lignes
modifiées (environ trois mutants par ligne en Python) :

| | Lignes par lot | Lots au plus | Un seul lot jusqu'à |
|---|---|---|---|
| Python (`LINES_PER_SHARD`, `MAX_SHARDS` de `scripts/mutate_diff.py`) | 60 | 6 | 180 mutants environ |
| Front (mêmes noms dans `frontend/scripts/mutate-diff.mjs`) | 600 | 4 | 480 mutants environ |

Chaque lot repaie la préparation (installation, statistiques, tests sans
mutation) : une petite PR n'en a donc qu'un, et une PR sans fichier du langage
aucun. `--shard 2/6` lance un seul lot (côté front,
`npm run mutate:diff -- <ref> --shard 2/3`), `--plan` affiche le découpage sans
rien muter. Les lots partagent la même liste, celle du commit du run : chaque
mutant est testé une fois, dans un seul lot, et un survivant ou un mutant non
testé fait échouer le sien. Python distribue les mutants un par un (sauf ceux
qu'une justification peut couvrir, gardés ensemble par fonction), si bien que
les plus longs se répartissent ; le front distribue des plages entières, car
StrykerJS ignore un mutant à cheval sur deux plages : une très grande plage (un
nouveau fichier) reste dans un seul lot. Le titre de chaque résumé dit de quel
lot il s'agit.

Les deux sortent en 0 quand rien n'est à muter, en le disant, en 1 s'il reste
un survivant non justifié (ou, côté Python, arrêtées à leur limite de temps), et en 2 quand git ou l'outil de mutation échoue (une
base inconnue, par exemple, n'est jamais prise pour un diff vide).

#### Justifier un mutant équivalent

Un mutant équivalent ne change rien à ce que fait le code (`"IS NULL"` →
`"is null"` en SQL, un en-tête HTTP en minuscules…) : aucun test ne peut le tuer.
Il se justifie à côté du code, avec sa raison, et non plus dans la PR : la
justification reste là pour les PR suivantes, et la relecture la voit dans le
diff. Un mutant justifié ne fait pas échouer ; le résumé du run le liste quand
même, avec son diff et sa raison.

- Python, sur la ligne mutée ou dans les commentaires juste au-dessus (la
  raison peut continuer sur les lignes de commentaire suivantes) :

  ```python
  # equivalent mutant: SQL keywords are case-insensitive
  where = ["kind='car'", "price IS NOT NULL"]
  ```

  Le commentaire couvre les survivants d'**un seul endroit** des lignes qu'il
  vise. Les variantes d'une même chaîne (casse, `XX…XX`) sont un endroit ; une
  autre chaîne, un opérateur, une constante ou chaque argument d'un appel en sont
  un autre (l'argument remplacé par `None` et le même retiré n'en font qu'un). Quand la raison vaut vraiment pour plusieurs, elle en dit le nombre
  (l'exemple ci-dessus, avec deux chaînes qui survivent) :

  ```python
  # equivalent mutant (2): SQL keywords are case-insensitive
  where = ["kind='car'", "price IS NOT NULL"]
  ```

  S'il survit plus d'endroits qu'annoncé, tous les survivants de la
  justification échouent, et le résumé dit combien il y en a : un mutant qu'un
  test peut tuer ne se cache pas derrière la phrase de son voisin. Sinon, couper
  la ligne pour que chaque endroit ait sa raison. Le nombre est un plafond.
  Limite : un survivant seul est excusé quel qu'il soit ; la relecture lit son
  diff dans le résumé. Pour que le compte soit juste en CI, les mutants d'une
  fonction qu'une justification peut couvrir vont dans le même lot.
- Front, avec la directive de Stryker, qui vise un mutateur précis :

  ```ts
  // Stryker disable next-line StringLiteral: the header name is case-insensitive
  ```

  Sans raison après les deux-points, la directive n'excuse rien : le mutant
  compte comme un survivant.

## Grille

### Pré-production — à chaque PR (`.github/workflows/ci.yml`)

| Catégorie | Outil | État |
|---|---|---|
| Unit tests | pytest (`tests/`), Vitest (`frontend/src/**/*.test.ts`) | ✅ |
| Functional tests | `TestClient` FastAPI sur les routes (`tests/test_api.py`, `tests/test_web.py`), outils MCP (`tests/test_mcp_tools.py`) ; boucle de l'assistant avec le vrai serveur MCP par le transport mémoire du SDK et un modèle scripté (`tests/test_assistant_loop.py`, `tests/test_api_chats.py`) ; agents fournis et personnels, liste d'outils appliquée par le serveur, isolation (`tests/test_api_agents.py`) ; documents envoyés, extraits, joints à un chat et lus par `read_document` (`tests/test_api_documents.py`, `tests/test_documents_store.py`, PDF faits main dans `tests/pdfs.py`) ; alertes du worker à horloge figée (`run_once(now=…)`) : nouvelles annonces et baisses de prix une seule fois, fenêtre de décantation, une notification par personne et par annonce, filigrane qui n'avance que jusqu'au dernier événement lu, récapitulatif e-mail (`tests/test_worker_alerts.py`) ; notifications lues / non lues et isolation (`tests/test_api_notifications.py`) ; quota du mois (mois civil UTC, mesure la plus remplie, blocage à 100 %, réglage et retour au défaut par l'admin), comptes désactivés et supprimés avec leurs fichiers, invitations révoquées, état du service et test d'un fournisseur (`tests/test_api_admin.py`) ; changement de mot de passe (l'actuel exigé, au rythme du login, les autres sessions fermées), sessions listées et fermées par leur seul propriétaire, expiration après 7 jours d'inactivité, lien de réinitialisation à usage unique, refus de plusieurs workers (`tests/test_api_password.py`) | ✅ |
| Component tests | Vitest + Testing Library : barre latérale, explorateur (puces, tri, tiroir de filtres, pagination, états vide/erreur), fiche, carte des résultats et carte des communes (MapLibre simulé : couches, bulles, bascule Plan/Satellite/3D, repli sans fond), page Carte (légende, panneau de commune, recherche → centrage), page Agents (création, édition, erreurs, suppression), chat avec un agent, page Documents (envoi, refus, suppression), « + » du composeur (joindre, retirer, envoyer un PDF), dictée | ✅ |
| Static analysis | Ruff, mypy (annotations obligatoires dans `arpent/api`, `arpent/tools`, `arpent/appdb` et `arpent/assistant`), Bandit, tsc strict, ESLint, CodeQL (`codeql.yml`) | ✅ |
| Coverage | pytest-cov et Vitest v8 publient la couverture dans l’onglet *Summary*. Python exige 60 % au total et **90 %** sur l’ensemble des paquets définis par [`STRICT_COVERAGE`](../scripts/verify.py). Le [front](../frontend/vite.config.ts) exige 80 % des lignes, instructions et fonctions, et 75 % des branches. | ✅ |
| Lint tests | ruff, ESLint, Prettier, actionlint, hadolint (`deploy/Dockerfile`, `.devcontainer/Dockerfile`, `.devcontainer/coder/Dockerfile`, `docker/dvf/Dockerfile`) | ✅ |
| Smoke tests | Le wheel installé sert `/healthz`, la SPA et OpenAPI. Sans session, `/legacy`, `/api/v1/listings` et `/api/v1/nope` répondent 401. Le job facultatif `docker` construit l’image et lance la pile Compose (API, MCP, worker, Caddy) sur les données de démo. `deploy/smoke.sh` vérifie les sondes, HSTS et Permissions-Policy, les refus d’accès (401, `/metrics` en 404), la connexion admin, la recherche, `list_tools` avec jeton et le 401 sans jeton, l’adresse du visiteur dans le journal d’audit, le chat avec un fournisseur factice et les métriques internes. Le job facultatif `devcontainer` construit `.devcontainer/` avec la CLI officielle, exécute le script de création, pytest, Vitest et un test Playwright. Il lance `arpent-serve demo` depuis le dossier personnel et vérifie que `/healthz` répond après la fin de la commande sur le port par défaut puis sur le port 8020 (`ARPENT_DEMO_PORT`). | ✅ |
| Penetration (audits) | pip-audit sur `requirements-dev.lock` et `deploy/requirements.lock` (l'image), `npm audit --audit-level=high` sur tout `frontend/package-lock.json`, outils de dev compris (vite, vitest, Playwright, ESLint, openapi-typescript tournent sur la CI et les postes), gitleaks sur l'historique | ✅ |
| Fuzz tests | schemathesis génère des requêtes pour chaque route de l'OpenAPI (`tests/test_api_fuzz.py`, 25 exemples par route en PR, `ARPENT_FUZZ_EXAMPLES` en nightly) ; hypothesis sur le parseur de mots-clés ; octets arbitraires derrière un en-tête `%PDF-` envoyés à l'extraction (toujours une réponse, jamais un plantage) ; pages et payloads quelconques (texte, HTML, JSON récursif, JSON trop profond ou aux nombres trop longs pour Python) donnés aux parseurs SeLoger et leboncoin, et n'importe quelle valeur JSON (NaN et infinis compris) dans n'importe quel champ, à toute profondeur, d'une annonce leboncoin, d'une carte SeLoger ou d'un blob UFRN de fiche SeLoger : jamais d'exception, toujours un résultat du type annoncé (`tests/test_seloger_parser.py`, `tests/test_leboncoin_parser.py`, `changed_anywhere` de `tests/strategies.py`) ; texte quelconque donné à la garde anti-SSRF : rendu tel quel ou `ValueError`, rien d'autre (`tests/test_url_safety.py`) | ✅ |
| Property based | hypothesis : motifs de mots-clés sans métacaractère, toute coordonnée valide acceptée (`tests/test_cache_search.py`) ; une recherche par mots-clés répond pareil (mêmes annonces, même ordre, mêmes extraits) avec et sans l'index des mots, pour des annonces, des réécritures hors du store et des requêtes quelconques (`tests/test_keyword_index.py`), et tout texte donne à l'index les mots que DuckDB y laisse (`tests/test_wordindex.py`) ; `borrowing_capacity` jamais négatif, croissant avec le revenu et l'apport, décroissant avec le taux (`tests/test_borrowing.py`) ; prix d’offre conseillé jamais au-dessus du prix affiché, première offre ≤ visée ≤ plafond, lignes dont la somme est l’offre visée (`tests/test_offer.py`) ; parseurs SeLoger et leboncoin (`tests/test_seloger_parser.py`, `tests/test_leboncoin_parser.py`, pages synthétiques dans `tests/seloger_fixtures.py`) : un prix lu est toujours fini et ≥ 0, un champ d'un autre type que celui lu se lit comme s'il était absent (même annonce que sans lui, le reste lu : `a_wrong_type_somewhere` de `tests/strategies.py`), un nombre écrit à la française se relit à l'identique, les URL SeLoger construites restent en https sur www.seloger.com avec un chemin en slugs et des filtres qui se relisent, une borne de prix ou de surface infinie ou NaN n'en est pas une (`tests/test_filters.py`), une liste d'annonces placée n'importe où dans le JSON est retrouvée, chaque carte de la page de résultats donne une annonce, dans l'ordre ; `public_http_url` refuse toute IP privée, de bouclage, link-local, multicast ou réservée (v4, v6, IPv4 dans l'IPv6, écritures anciennes `127.1`, `0x7f.0.0.1`, `0177.0.0.1`), tout schéma autre que http(s) et toute URL avec identifiants, et laisse passer les noms et adresses publics (`tests/test_url_safety.py`). Les bugs trouvés et pas encore corrigés sont épinglés en `xfail(strict=True)` avec fichier et ligne. Aucune limite en temps réel (ni `deadline` ni `too_slow`) : une machine chargée ne fait échouer aucune propriété. Budget : celui de la PR par défaut (en CI, Hypothesis charge son profil `ci`, dérandomisé), 20 fois plus la nuit (profil `nightly`, `tests/hypothesis_profiles.py` ; un budget propre à un test passe par `examples(n)` pour grandir avec le profil) | ✅ |
| Benchmark | pytest-benchmark sur 20 000 annonces (`tests/test_benchmarks.py`, dont la requête bbox de la carte), job `benchmark` avec tableau dans le résumé du run | ✅ |
| Mutation tests (diff) | jobs `mutation-diff` (*Mutation (diff, Python)*) et `mutation-diff-front` (*Mutation (diff, front)*), côte à côte, non requis, coupés en lots pour une grande PR par `mutation-plan` (*Mutation (plan)* ; GitHub ajoute le lot au nom du job : `(2/6)`), base = premier parent du commit de fusion que la CI construit, c'est-à-dire `main` au moment du run (pas `pull_request.base.sha`, resté à l'ouverture de la PR, qui ferait muter les lignes des PR fusionnées depuis) : mutmut sur les mutants des lignes modifiées de `arpent/`, dans les fonctions qui en contiennent une (`scripts/mutate_diff.py`), StrykerJS sur les plages modifiées de `frontend/src` (`npm run mutate:diff`) ; tout mutant non détecté sur une ligne modifiée fait échouer son job, sauf un équivalent justifié dans le code, et chacun figure dans le résumé du run ; chaque moitié est sautée, en le disant dans le résumé, quand aucun fichier de son langage n'a changé, et chaque lot s'arrête à 30 min sur les 35 de son job en disant où il en est (mutmut : survivants parmi les mutants testés et nombre de non testés ; StrykerJS, qui ne rend ses verdicts qu'à la fin : sa dernière progression), le job échouant alors (voir « Mutation des lignes modifiées ») | ✅ |
| Contract tests | instantanés de `list_tools` du MCP et de l'OpenAPI (`tests/contracts/`, `tests/test_contracts.py`), et des agents fournis (rôle, outils : `agents.json`) ; client TS `frontend/src/api/schema.d.ts` régénéré depuis l'OpenAPI figée, tout diff casse la CI ; adaptateurs LLM (compatible OpenAI, Anthropic) contre des flux SSE enregistrés via `httpx.MockTransport` (`tests/test_assistant_providers.py`) | ✅ |
| Acceptance tests | Playwright (`frontend/e2e/explorer.spec.ts`) : recherche « appartements vus mer à la Ciotat » → puces → résultats, Vente/Location, tri par décote, tiroir de filtres, liste ↔ carte, fiche + favori + vues récentes ; desktop et mobile ; `chat.spec.ts` : la capture La Ciotat jouée par le modèle scripté de `e2e/server.py`, qui appelle les vrais outils MCP (transport mémoire) sur le monde de démo → carte « Annonces à La Ciotat », rechargement, vue scindée, axe ; `chat-comparison.spec.ts` : « lequel est le mieux entre le 1 et le 3 ? » → tableau comparatif dans la réponse, rechargement, page de comparaison et retour, vente contre location refusée, axe ; `map.spec.ts` : « appartement 3 pièces à Nancy » → carte centrée → bulle → panneau → explorateur pré-filtré, bascules Marché/Fond, axe, fonds de carte coupés, mailles réellement rendues ; `agents.spec.ts` : agents fournis, création d'un agent, conversation avec lui (outil hors liste refusé par le serveur), suppression, axe ; `documents.spec.ts` : envoi d'un PDF (texte extrait par l'API), « Analyser » → conversation avec le document joint, suppression, faux PDF refusé, axe ; `notifications.spec.ts` : alertes produites par le vrai worker sur le monde de démo (nouvelle annonce, baisse de prix), badge, marquer comme lu, interrupteurs d'une recherche, axe ; `accounts.spec.ts` : invitation, changement de mot de passe qui ferme l'autre session, lien de réinitialisation créé depuis l'administration, axe ; `home.spec.ts` : accueil (question posée à l'assistant, nouveautés des alertes), Tarifs, administration (comptes, invitation créée puis révoquée, état du service), axe | ✅ |
| Regression tests | captures visuelles Playwright (`visual.spec.ts`) de l'explorateur et de la fiche, sombre et clair, desktop et mobile. Les références, dans `frontend/e2e/__snapshots__/`, ont été rendues sur le runner GitHub (le poste local rend les polices autrement) ; la CI tourne en `--update-snapshots=none` : une référence manquante ou un écart au-delà de 1 % des pixels fait échouer le run. Après un changement visuel voulu, le workflow manuel *Visual snapshots* refait les références sur le runner et les committe sur la branche (voir « Refaire les captures de référence ») | ✅ |
| Usability / UI-UX | axe-core (`@axe-core/playwright`) sans aucune violation sur l'explorateur et la fiche, en desktop et en Pixel 7 ; contrastes AA (orange foncé `accent-strong` pour le texte blanc) | ✅ |
| Threat modeling | [THREAT_MODEL.md](THREAT_MODEL.md), un test par mesure | ✅ v1, revu à chaque lot |
| Config tests | Alembic `check` (aucun changement de modèle sans migration) sur Postgres en CI, et modèles comparés aux migrations sur SQLite (`tests/test_appdb.py`) ; `providers.yaml` validé au chargement (`tests/test_assistant_config.py`) ; toute variable lue par le code figure dans `.env.example`, toute action GitHub est épinglée par SHA et toute image (Dockerfiles de `deploy/`, `.devcontainer/` et `.devcontainer/coder/`, compose, workflows) par digest (`tests/test_config_files.py`) ; `docker compose config` (job `docker`) | ✅ |
| Integration tests | job `integration` : Postgres 16 en service GitHub, migrations aller-retour et services de comptes (`ARPENT_TEST_POSTGRES_URL`) ; Redis 7 en service GitHub, limites, cache, reprise du chat et compteurs partagés, deux vrais processus `arpent-api` qui refusent au même total qu'un seul (`ARPENT_TEST_REDIS_URL`) ; migration 0005 (alertes, notifications) aller-retour ; pile complète api + mcp + worker + Caddy dans le job `docker` et la nuit (`chaos`) | ✅ |
| Tap compare | `/api/v1/map/communes` contre `web.data.cells` de `/legacy` sur le même jeu de données : mêmes mailles, mêmes ventes, mêmes médianes (`tests/test_map_communes.py`) | ✅ |
| Formal verification | hors périmètre : remplacée par des invariants hypothesis documentés | — |

### Nightly (`.github/workflows/nightly.yml`, chaque nuit et à la demande)

| Catégorie | Outil | État |
|---|---|---|
| Mutation tests | en PR, les lignes modifiées (jobs `mutation-diff`, Python, et `mutation-diff-front`, voir la grille par PR) ; la nuit, mutmut sur tout `tools/borrowing.py` (`[tool.mutmut]` du `pyproject.toml`) ; score affiché dans le résumé, échec sous 95 % ; 368 mutants tués sur 375, les 7 restants équivalents (même sortie pour toute entrée) ; survivants en artefact | ✅ |
| Fuzz tests (long) | schemathesis à 500 exemples par route (`ARPENT_FUZZ_EXAMPLES`) ; toutes les propriétés hypothesis (`pytest tests -m hypothesis --hypothesis-profile=nightly`, schemathesis à part) à 20 fois leur budget de PR, avec une graine nouvelle chaque nuit et le blob qui rejoue un échec ; 20 min au plus | ✅ |
| Benchmark (tendance) | pytest-benchmark : le code de la dernière nuit réussie (son commit est dans l'artefact, gardé 30 jours) est remesuré sur la même machine, en alternance avec celui du jour (`scripts/bench_compare.py`) ; échec si une médiane prend plus de 20 %, et le reste jusqu'à la correction | ✅ |
| Performance / Load | k6 (`perf/load.js`) : recherche, carte, parseur, montée à 30 utilisateurs ; p95 < 800 ms, < 1 % d'erreurs | ✅ |
| Soak tests | k6 (`perf/soak.js`) : 5 requêtes/s pendant 30 min ; p95 < 500 ms, p99 < 1,5 s | ✅ |
| Penetration | OWASP ZAP baseline (règles passives) sur `e2e/server.py` ; rapport en artefact | ✅ |
| Usability | Lighthouse CI (`perf/lighthouserc.json`) : accessibilité et bonnes pratiques ≥ 0,9 bloquants, performance ≥ 0,8 signalée | ✅ |
| Restauration | sauvegarde de la pile → restauration dans un volume vide (`python -m arpent.backup restore`) → la pile redémarre dessus et `smoke.sh` passe (job `chaos`) | ✅ |
| Chaos testing | `deploy/chaos.sh` sur la pile compose : MCP arrêté → sondes vertes, l'admin le voit en panne, le chat répond quand même ; MCP relancé → retour à la normale. API tuée (`docker compose kill -s SIGKILL`) au milieu d'un flot d'écritures (favoris), puis relancée → sondes vertes, connexion, **chaque écriture acquittée (2xx) avant le kill est toujours là**. Worker tué (SIGKILL de son conteneur) en pleine réponse d'un agent (fournisseur `stalled` : le même hôte muet, attendu jusqu'à 120 s), puis relancé → une question posée pendant la panne reçoit sa réponse, puis la question coupée par le kill est arrêtée par son propriétaire. Après chaque kill, `app.db` et `listings.db` passent `PRAGMA integrity_check`, ouverts en lecture seule dans le conteneur. DuckDB absent → 503 propre (`SMOKE_NO_DATA=1`). LLM muet : un conteneur `arpent-silent` accepte la connexion sans répondre ; le tour finit au délai du fournisseur `silent` (3 s) par un événement `error`, sans token compté. Même scénario en pytest (`tests/test_chaos_slow_llm.py`) | ✅ |
| Shadowing / teeing, évals LLM | conversations de référence contre un vrai modèle | ⏳ attend une clé de fournisseur en secret (décision du propriétaire) |
| Stryker (front) | les lignes modifiées de chaque PR (job `mutation-diff-front`) ; une passe complète du front la nuit | ⏳ passe complète plus tard |

### Release et production (`release.yml`, `deploy.yml`)

| Catégorie | Mise en œuvre | État |
|---|---|---|
| Image | à chaque CI verte sur `main` (patch suivant tagué d'office) ou sur un tag `v*` : image construite, scannée par trivy (HIGH/CRITICAL corrigeables bloquants) **avant** publication sur GHCR, SBOM SPDX joint à la release, attestation de provenance | ✅ |
| Canarying | staging puis production (relecteurs requis sur l'environnement `production`), smoke après chaque déploiement ; retour arrière = `deploy.yml` lancé à la main avec le tag précédent | ✅ (inactif tant que les environnements ne sont pas configurés) |
| Feature flags | `FEATURE_*` : à créer avec la première fonctionnalité qui en a besoin | ⏳ |
| Monitoring | `/healthz`, `/readyz`, healthchecks Docker, `/metrics` Prometheus (`ARPENT_METRICS=1`, privé) ; Sentry/GlitchTip en option | ✅ (Sentry ⏳) |
| Logs / Tracing | logs JSON (`ARPENT_LOG_FORMAT=json`, défaut de l'image) ; OpenTelemetry, py-spy à la demande | ✅ (OTel ⏳) |
| Real user monitoring | web-vitals envoyées à `/api/v1/rum` | ⏳ |
| Auditing | table `audit_log` : connexions, échecs, invitations, inscriptions, actions de l'admin (`tests/test_api_accounts.py`, `tests/test_api_admin.py`) ; appels d'outils dans `tool_calls` | ✅ |
| A/B tests | variantes de prompt d'agent derrière un flag, évaluées hors ligne | ⏳ |

## Règles

- **Hors ligne par défaut.** Aucun test de PR n'appelle leboncoin, BrightData,
  un fournisseur LLM ni une API open data. Les tests qui en ont besoin passent
  en nightly, derrière un secret.
- **Un run qui ne vérifie rien échoue** : `tests/conftest.py` fait échouer une
  session où tous les tests ont été ignorés.
- **Contrat modifié volontairement** : régénérer les instantanés avec
  `UPDATE_SNAPSHOTS=1 .venv/bin/python -m pytest tests/test_contracts.py`, puis
  committer le diff — il documente le changement pour la relecture.
- Les dépendances Python de CI sont figées dans `requirements-dev.lock`.
  Régénération :
  `uv pip compile pyproject.toml --extra dev --universal --python-version 3.11 -o requirements-dev.lock`.
  Celles de l'image, dans `deploy/requirements.lock`, se régénèrent ensuite
  (elles reprennent les versions du premier) avec la commande écrite en tête
  du fichier ; elles comprennent les extras `postgres` et `redis`, pour que
  les profils de compose marchent sans reconstruire l'image.
  Côté front, c'est `frontend/package-lock.json`.
