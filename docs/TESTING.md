# Batterie de tests

Ce document fait correspondre chaque catégorie de la grille de référence
(« Pre-production / Testing in production ») à un outil concret, à l'endroit où
il tourne et au lot du [plan web](PLAN-WEB.md) qui l'apporte. Un test n'est
marqué ✅ que s'il tourne vraiment en CI ; les autres indiquent leur lot.

## Lancer en local

```bash
# Python : lint, types, sécurité, tests + couverture
.venv/bin/python -m ruff check .
.venv/bin/mypy arpent/api
.venv/bin/bandit -q -c pyproject.toml -r arpent/api
.venv/bin/python -m pytest -q --cov
# Les propriétés hypothesis seules, au budget de la nuit (20 fois celui de la PR)
.venv/bin/python -m pytest tests -m hypothesis --ignore=tests/test_api_fuzz.py --hypothesis-profile=nightly

# Front
cd frontend
npm ci
npm run format:check && npm run lint && npm run typecheck
npm run coverage
npm run build          # écrit dans arpent/api/static, servi par arpent-api

# E2E : Playwright contre arpent-api sur le monde de démo (e2e/server.py), hors ligne
npx playwright install chromium     # ou PW_CHROMIUM_PATH=/chemin/vers/chromium
npm run e2e                          # build + scénarios + axe + captures visuelles
npm run gen:api                      # régénère le client TS depuis l'OpenAPI figée
npm run screenshots                  # refait les images du README (docs/images/)
```

Les images du README sont prises par `e2e/screenshots/readme.spec.ts`, sur un
serveur de démo neuf qui ne sert qu'à elles. Le workflow manuel
*README screenshots* les refait sur un runner GitHub, où les fonds de carte se
chargent ; l'artefact `screenshots` contient les fichiers à committer.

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
qui survit sur une ligne modifiée est tué par un nouveau test, ou justifié
comme équivalent (même comportement pour toute entrée) dans la PR. mutmut ne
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

- Python : `scripts/mutate_diff.py` mute avec mutmut les seules fonctions de
  `arpent/` qui contiennent une ligne modifiée (hors tests, `migrations/` et
  `__main__.py`), puis ne garde que les survivants dont la ligne mutée est
  dans le diff, affichés avec `mutmut show`. Sa configuration se pose sur
  `[tool.mutmut]` (celle de la nuit) sans la changer, et il travaille dans
  `mutants-diff/`, vidé à chaque lancement. Il commence par passer la suite une
  fois (hors fuzz schemathesis et benchmarks) pour savoir quels tests couvrent
  quelles fonctions : compter un quart d'heure dans Coder pour une fonction
  modifiée (la suite elle-même en prend l'essentiel). mutmut ne mute ni le code
  hors fonction ni les fonctions décorées (hors `@staticmethod` et
  `@classmethod`) : ces lignes sont listées, sans échec.
- Front : `npm run mutate:diff` passe à StrykerJS (`stryker.config.mjs`, runner
  Vitest) les plages modifiées de `src/**/*.{ts,tsx}` hors tests, aides de test,
  `.d.ts` et `main.tsx` (`scripts/changed-ranges.mjs`) ; tout mutant non
  détecté (survivant ou sans couverture) fait échouer la commande.

Les deux sortent en 0 quand rien n'est à muter, en le disant, en 1 s'il reste
un survivant, et en 2 quand git ou l'outil de mutation échoue (une base
inconnue, par exemple, n'est jamais prise pour un diff vide).

## Grille

### Pré-production — à chaque PR (`.github/workflows/ci.yml`)

| Catégorie | Outil | État |
|---|---|---|
| Unit tests | pytest (`tests/`), Vitest (`frontend/src/**/*.test.ts`) | ✅ |
| Functional tests | `TestClient` FastAPI sur les routes (`tests/test_api.py`, `tests/test_web.py`), outils MCP (`tests/test_mcp_tools.py`) ; boucle de l'assistant avec le vrai serveur MCP par le transport mémoire du SDK et un modèle scripté (`tests/test_assistant_loop.py`, `tests/test_api_chats.py`) ; agents fournis et personnels, liste d'outils appliquée par le serveur, isolation (`tests/test_api_agents.py`) ; documents envoyés, extraits, joints à un chat et lus par `read_document` (`tests/test_api_documents.py`, `tests/test_documents_store.py`, PDF faits main dans `tests/pdfs.py`) ; alertes du worker à horloge figée (`run_once(now=…)`) : nouvelles annonces et baisses de prix une seule fois, fenêtre de décantation, une notification par personne et par annonce, filigrane qui n'avance que jusqu'au dernier événement lu, récapitulatif e-mail (`tests/test_worker_alerts.py`) ; notifications lues / non lues et isolation (`tests/test_api_notifications.py`) ; quota du mois (mois civil UTC, mesure la plus remplie, blocage à 100 %, réglage et retour au défaut par l'admin), comptes désactivés et supprimés avec leurs fichiers, invitations révoquées, état du service et test d'un fournisseur (`tests/test_api_admin.py`) ; changement de mot de passe (l'actuel exigé, au rythme du login, les autres sessions fermées), sessions listées et fermées par leur seul propriétaire, expiration après 7 jours d'inactivité, lien de réinitialisation à usage unique, refus de plusieurs workers (`tests/test_api_password.py`) | ✅ |
| Component tests | Vitest + Testing Library : barre latérale, explorateur (puces, tri, tiroir de filtres, pagination, états vide/erreur), fiche, carte des résultats et carte des communes (MapLibre simulé : couches, bulles, bascule Plan/Satellite/3D, repli sans fond), page Carte (légende, panneau de commune, recherche → centrage), page Agents (création, édition, erreurs, suppression), chat avec un agent, page Documents (envoi, refus, suppression), « + » du composeur (joindre, retirer, envoyer un PDF), dictée | ✅ |
| Static analysis | ruff, mypy strict sur `arpent/api`, bandit, tsc strict, ESLint, CodeQL (`codeql.yml`) | ✅ |
| Coverage | pytest-cov + Vitest v8, résumé dans l'onglet *Summary* du run ; seuils : 60 % global Python, **90 %** sur `arpent/api` et `arpent/tools`, 80 % front | ✅ |
| Lint tests | ruff, ESLint, Prettier, actionlint, hadolint (`deploy/Dockerfile`, `.devcontainer/Dockerfile`) | ✅ |
| Smoke tests | le wheel installé démarre ; `/healthz`, SPA, `/legacy`, OpenAPI, 404 JSON ; job `docker` (non requis) : image construite, pile compose (api, mcp, worker, Caddy) sur le monde de démo, `deploy/smoke.sh` : sondes, HSTS et Permissions-Policy, accès fermé (401, `/metrics` en 404), connexion admin, recherche, `list_tools` du MCP avec le jeton et 401 sans, adresse du visiteur (et non celle de Caddy) dans le journal d'audit, un message de chat (fournisseur factice), métriques ; job `devcontainer` (non requis) : `.devcontainer/` construit par la CLI officielle, script de création exécuté, puis pytest, Vitest et un test Playwright dans le conteneur, et `arpent-serve demo` lancé depuis le dossier personnel, qui répond sur `/healthz` après la fin de la commande, puis de nouveau sur le port 8020 (`ARPENT_DEMO_PORT`, celui des agents qui montrent leur travail) | ✅ |
| Penetration (audits) | pip-audit sur `requirements-dev.lock` et `deploy/requirements.lock` (l'image), `npm audit --audit-level=high` sur tout `frontend/package-lock.json`, outils de dev compris (vite, vitest, Playwright, ESLint, openapi-typescript tournent sur la CI et les postes), gitleaks sur l'historique | ✅ |
| Fuzz tests | schemathesis génère des requêtes pour chaque route de l'OpenAPI (`tests/test_api_fuzz.py`, 25 exemples par route en PR, `ARPENT_FUZZ_EXAMPLES` en nightly) ; hypothesis sur le parseur de mots-clés ; octets arbitraires derrière un en-tête `%PDF-` envoyés à l'extraction (toujours une réponse, jamais un plantage) ; pages et payloads quelconques (texte, HTML, JSON récursif, JSON trop profond ou aux nombres trop longs pour Python) donnés aux parseurs SeLoger et leboncoin : jamais d'exception, toujours un résultat du type annoncé (`tests/test_seloger_parser.py`, `tests/test_leboncoin_parser.py`) ; texte quelconque donné à la garde anti-SSRF : rendu tel quel ou `ValueError`, rien d'autre (`tests/test_url_safety.py`) | ✅ |
| Property based | hypothesis : motifs de mots-clés sans métacaractère, toute coordonnée valide acceptée (`tests/test_cache_search.py`) ; `borrowing_capacity` jamais négatif, croissant avec le revenu et l'apport, décroissant avec le taux (`tests/test_borrowing.py`) ; parseurs SeLoger et leboncoin (`tests/test_seloger_parser.py`, `tests/test_leboncoin_parser.py`, pages synthétiques dans `tests/seloger_fixtures.py`) : un prix lu est toujours fini et ≥ 0, un nombre écrit à la française se relit à l'identique, les URL SeLoger construites restent en https sur www.seloger.com avec un chemin en slugs et des filtres qui se relisent, une liste d'annonces placée n'importe où dans le JSON est retrouvée, chaque carte de la page de résultats donne une annonce, dans l'ordre ; `public_http_url` refuse toute IP privée, de bouclage, link-local, multicast ou réservée (v4, v6, IPv4 dans l'IPv6, écritures anciennes `127.1`, `0x7f.0.0.1`, `0177.0.0.1`), tout schéma autre que http(s) et toute URL avec identifiants, et laisse passer les noms et adresses publics (`tests/test_url_safety.py`). Les bugs trouvés et pas encore corrigés sont épinglés en `xfail(strict=True)` avec fichier et ligne. Budget : celui de la PR par défaut (en CI, Hypothesis charge son profil `ci`, dérandomisé), 20 fois plus la nuit (profil `nightly`, `tests/hypothesis_profiles.py` ; un budget propre à un test passe par `examples(n)` pour grandir avec le profil) | ✅ |
| Benchmark | pytest-benchmark sur 20 000 annonces (`tests/test_benchmarks.py`, dont la requête bbox de la carte), job `benchmark` avec tableau dans le résumé du run | ✅ |
| Mutation tests (diff) | job `mutation-diff` (*Mutation (diff)*, non requis), base = commit de base de la PR : mutmut sur les fonctions de `arpent/` qui contiennent une ligne modifiée (`scripts/mutate_diff.py`), StrykerJS sur les plages modifiées de `frontend/src` (`npm run mutate:diff`) ; tout mutant non détecté sur une ligne modifiée fait échouer le job et figure dans le résumé du run ; chaque moitié est sautée, en le disant dans le résumé, quand aucun fichier de son langage n'a changé (voir « Mutation des lignes modifiées ») | ✅ |
| Contract tests | instantanés de `list_tools` du MCP et de l'OpenAPI (`tests/contracts/`, `tests/test_contracts.py`), et des agents fournis (rôle, outils : `agents.json`) ; client TS `frontend/src/api/schema.d.ts` régénéré depuis l'OpenAPI figée, tout diff casse la CI ; adaptateurs LLM (compatible OpenAI, Anthropic) contre des flux SSE enregistrés via `httpx.MockTransport` (`tests/test_assistant_providers.py`) | ✅ |
| Acceptance tests | Playwright (`frontend/e2e/explorer.spec.ts`) : recherche « appartements vus mer à la Ciotat » → puces → résultats, Vente/Location, tri par décote, tiroir de filtres, liste ↔ carte, fiche + favori + vues récentes ; desktop et mobile ; `chat.spec.ts` : la capture La Ciotat jouée par le modèle scripté de `e2e/server.py`, qui appelle les vrais outils MCP (transport mémoire) sur le monde de démo → carte « Annonces à La Ciotat », rechargement, vue scindée, axe ; `map.spec.ts` : « appartement 3 pièces à Nancy » → carte centrée → bulle → panneau → explorateur pré-filtré, bascules Marché/Fond, axe, fonds de carte coupés, mailles réellement rendues ; `agents.spec.ts` : agents fournis, création d'un agent, conversation avec lui (outil hors liste refusé par le serveur), suppression, axe ; `documents.spec.ts` : envoi d'un PDF (texte extrait par l'API), « Analyser » → conversation avec le document joint, suppression, faux PDF refusé, axe ; `notifications.spec.ts` : alertes produites par le vrai worker sur le monde de démo (nouvelle annonce, baisse de prix), badge, marquer comme lu, interrupteurs d'une recherche, axe ; `accounts.spec.ts` : invitation, changement de mot de passe qui ferme l'autre session, lien de réinitialisation créé depuis l'administration, axe ; `home.spec.ts` : accueil (question posée à l'assistant, nouveautés des alertes), Tarifs, administration (comptes, invitation créée puis révoquée, état du service), axe | ✅ |
| Regression tests | captures visuelles Playwright (`visual.spec.ts`) de l'explorateur et de la fiche, sombre et clair, desktop et mobile. Les références, dans `frontend/e2e/__snapshots__/`, ont été rendues sur le runner GitHub (le poste local rend les polices autrement) ; la CI tourne en `--update-snapshots=none` : une référence manquante ou un écart au-delà de 1 % des pixels fait échouer le run. Après un changement visuel voulu, le rapport Playwright (artefact `playwright-report`) montre l'attendu, l'obtenu et l'écart ; un run de branche en `--update-snapshots=changed` donne les fichiers à committer | ✅ |
| Usability / UI-UX | axe-core (`@axe-core/playwright`) sans aucune violation sur l'explorateur et la fiche, en desktop et en Pixel 7 ; contrastes AA (orange foncé `accent-strong` pour le texte blanc) | ✅ |
| Threat modeling | [THREAT_MODEL.md](THREAT_MODEL.md), un test par mesure | ✅ v1, revu à chaque lot |
| Config tests | Alembic `check` (aucun changement de modèle sans migration) sur Postgres en CI, et modèles comparés aux migrations sur SQLite (`tests/test_appdb.py`) ; `providers.yaml` validé au chargement (`tests/test_assistant_config.py`) ; toute variable lue par le code figure dans `.env.example`, toute action GitHub est épinglée par SHA et toute image (Dockerfiles de `deploy/` et `.devcontainer/`, compose, workflows) par digest (`tests/test_config_files.py`) ; `docker compose config` (job `docker`) | ✅ |
| Integration tests | job `integration` : Postgres 16 en service GitHub, migrations aller-retour et services de comptes (`ARPENT_TEST_POSTGRES_URL`) ; migration 0005 (alertes, notifications) aller-retour ; pile complète api + mcp + worker + Caddy dans le job `docker` et la nuit (`chaos`) | ✅ |
| Tap compare | `/api/v1/map/communes` contre `web.data.cells` de `/legacy` sur le même jeu de données : mêmes mailles, mêmes ventes, mêmes médianes (`tests/test_map_communes.py`) | ✅ |
| Formal verification | hors périmètre : remplacée par des invariants hypothesis documentés | — |

### Nightly (`.github/workflows/nightly.yml`, chaque nuit et à la demande)

| Catégorie | Outil | État |
|---|---|---|
| Mutation tests | en PR, les lignes modifiées (job `mutation-diff`, Python et front, voir la grille par PR) ; la nuit, mutmut sur tout `tools/borrowing.py` (`[tool.mutmut]` du `pyproject.toml`) ; score affiché dans le résumé, échec sous 95 % ; 368 mutants tués sur 375, les 7 restants équivalents (même sortie pour toute entrée) ; survivants en artefact | ✅ |
| Fuzz tests (long) | schemathesis à 500 exemples par route (`ARPENT_FUZZ_EXAMPLES`) ; toutes les propriétés hypothesis (`pytest tests -m hypothesis --hypothesis-profile=nightly`, schemathesis à part) à 20 fois leur budget de PR, avec une graine nouvelle chaque nuit et le blob qui rejoue un échec ; 20 min au plus | ✅ |
| Benchmark (tendance) | pytest-benchmark comparé à la nuit précédente (cache) : échec si une médiane prend plus de 20 % | ✅ |
| Performance / Load | k6 (`perf/load.js`) : recherche, carte, parseur, montée à 30 utilisateurs ; p95 < 800 ms, < 1 % d'erreurs | ✅ |
| Soak tests | k6 (`perf/soak.js`) : 5 requêtes/s pendant 30 min ; p95 < 500 ms, p99 < 1,5 s | ✅ |
| Penetration | OWASP ZAP baseline (règles passives) sur `e2e/server.py` ; rapport en artefact | ✅ |
| Usability | Lighthouse CI (`perf/lighthouserc.json`) : accessibilité et bonnes pratiques ≥ 0,9 bloquants, performance ≥ 0,8 signalée | ✅ |
| Restauration | sauvegarde de la pile → restauration dans un volume vide (`python -m arpent.backup restore`) → la pile redémarre dessus et `smoke.sh` passe (job `chaos`) | ✅ |
| Chaos testing | `deploy/chaos.sh` sur la pile compose : MCP arrêté → sondes vertes, l'admin le voit en panne, le chat répond quand même ; MCP relancé → retour à la normale. API tuée (`docker compose kill -s SIGKILL`) au milieu d'un flot d'écritures (favoris), puis relancée → sondes vertes, connexion, **chaque écriture acquittée (2xx) avant le kill est toujours là**. Worker tué (SIGKILL de son conteneur) en pleine réponse d'un agent (fournisseur `stalled` : le même hôte muet, attendu jusqu'à 120 s), puis relancé → une question posée pendant la panne reçoit sa réponse, puis la question coupée par le kill est arrêtée par son propriétaire. Après chaque kill, `app.db` et `listings.db` passent `PRAGMA integrity_check`, ouverts en lecture seule dans le conteneur. DuckDB absent → 503 propre (`SMOKE_NO_DATA=1`). LLM muet : un conteneur `arpent-silent` accepte la connexion sans répondre ; le tour finit au délai du fournisseur `silent` (3 s) par un événement `error`, sans token compté. Même scénario en pytest (`tests/test_chaos_slow_llm.py`) | ✅ |
| Shadowing / teeing, évals LLM | conversations de référence contre un vrai modèle | ⏳ attend une clé de fournisseur en secret (décision du propriétaire) |
| Stryker (front) | les lignes modifiées de chaque PR (job `mutation-diff`) ; une passe complète du front la nuit | ⏳ passe complète plus tard |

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
  Côté front, c'est `frontend/package-lock.json`.
