# Suivi du chantier « montée en charge » (au 2026-12-28)

Note de reprise, sur la branche de session seulement : elle ne se fusionne pas.
Elle dit où en est chaque branche `claude/…` poussée pour sauvegarde, ce qui a été
relu et vérifié par la session principale, et ce qui reste ouvert. Aucune PR n'est
ouverte ; aucune de ces branches n'a passé `scripts/verify.py` complet ni la mutation
(`scripts/mutate_diff.py`), qui viennent après l'accord du propriétaire.

Toutes les branches partent de `main` à `afdd64d`.

## Branches

| Branche | Sujet | État |
|---|---|---|
| `claude/recherche-plein-texte` | Mots-clés par index FTS5 au lieu d'un balayage regex | Relue, vérifiée. Attend l'accord pour la PR. |
| `claude/api-multi-processus-redis` | Plusieurs processus API, limites et caches partagés dans Redis (optionnel, `ARPENT_REDIS_URL`) | Relue, vérifiée, correctifs `take()` compris. |
| `claude/clickhouse-lot-1` | Cellules de la carte lues dans ClickHouse (optionnel) + `docs/PLAN-CLICKHOUSE.md` | Relue, vérifiée. Recommandation : garder en réserve, ne pas fusionner maintenant. |
| `claude/duckdb-curseurs` | Lectures DuckDB en parallèle, un curseur par lecture | 6 premiers commits relus et vérifiés. Suite en cours : propriétaire unique de la connexion DVF (`opendata._open_duckdb`). |
| `claude/chat-une-reponse-a-la-fois` | Une seule réponse en cours par conversation (index unique partiel) | 2 premiers commits relus et vérifiés (SQLite et Postgres). Commits suivants non relus. |
| `claude/communes-ligatures` | Une seule clé de nom de commune (« œ », tirets, apostrophes) | Relecture en cours : diff lu, ruff vert ; tests et latence de `duck.dvf_named` à confirmer. |
| `claude/journaux-url-sortantes` | Les journaux ne gardent plus identifiants, paramètres ni jetons d'une URL | Fuite corrigée (vérifié). **Défaut ouvert** : `logs.scrub` quadratique, déni de service (voir plus bas). Ne pas fusionner en l'état. |
| `claude/dvf-tables-rangees` | Tables `dvf_h3` et `dvf` triées à la construction | En cours, non relue. |
| `claude/avertissement-vente-stocke` | `scoring.sale_warning` recalculé pour chaque annonce de chaque réponse | En cours, non relue. |

## Mesures faites par la session principale

- **Carte, 4 M de ventes synthétiques, 16 clients** : DuckDB actuel 26 req/s ; sans le
  verrou seul 34 ; ClickHouse 80 ; DuckDB avec table triée par `(res, cell)` 156. À
  1 client : 66, 75, 80, 190. Mêmes lignes sur 300 vues pour les six variantes.
  Conclusion : le tri des tables est le gain principal, ClickHouse n'apporte rien à
  cette taille.
- **Connexion** : 30 mauvais mots de passe au même instant, 30 vérifiés sur `main`,
  5 sur la branche Redis (25 refusés en 429).
- **Curseurs** : pendant une lecture de 2,7 s, une lecture rapide attendait 2,3 s sur
  `main`, 0,5 à 9 ms sur la branche ; 8 lecteurs pendant 6 remplacements du fichier
  DVF, aucune erreur.
- **Recherche** (300 000 annonces) : 2,4 à 26 fois plus rapide selon la requête, mêmes
  pages ; test différentiel indépendant, 6 graines × 600 recherches identiques.
- **Journaux** : 9 secrets ou données personnelles visibles sur `main`, aucun sur la
  branche.

## Défauts ouverts

- **`claude/journaux-url-sortantes`** : `logs.scrub("a." * 50_000)` prend 6,1 s. Une
  requête anonyme `GET /` + `"a." * 30000` prend 2,4 s au lieu de 27 ms, et `/healthz`
  8,7 s pendant quatre requêtes de ce genre. Cause : le préfixe de schéma de `_URL`
  (`[A-Za-z][A-Za-z0-9+.-]*://`) rebalaie la ligne depuis chaque frontière de mot.
  Renvoyé à l'agent ; à refaire si son correctif n'est pas dans la branche.
- **Numéro de menace T29** pris par deux branches (Redis et journaux) dans
  `docs/THREAT_MODEL.md` : la seconde fusionnée passe en T30.
- **Conflits de fusion connus** : Redis × ClickHouse sur neuf fichiers
  (`.github/workflows/ci.yml`, `deploy/compose.yml`, `scripts/verify.py`,
  `tests/test_verify.py`, `tests/conftest.py`, `pyproject.toml`, trois docs) ;
  communes × ClickHouse sur `arpent/web/data.py`. `SCHEMA_VERSION` de `arpent/store.py`
  passe à 13 dans la branche recherche : toute autre branche qui migre le schéma est à
  renuméroter.
- **Signalés par les agents, pas encore pris en charge** (branche communes) : une ville
  tapée autrement que le libellé du site renvoie 0 annonce depuis le cache
  (`arpent/freshness.py`) ; `store.query_cohort_immo` compare avec `LOWER` de SQLite,
  ASCII seulement (« épinal » ne trouve pas « Épinal ») ; filtre `city` des voitures
  sensible à « œ » et aux tirets ; `rental_yield(city=…)` compte les homonymes d'autres
  départements.

## Décisions qui reviennent au propriétaire

- Ouvrir la PR de la recherche plein texte.
- ClickHouse : garder en réserve (recommandé) ou fusionner le lot 1 dormant.
- Redis : refus en 503 quand Redis ne répond pas ; au-delà de cinq connexions
  simultanées depuis une même adresse IP, les suivantes reçoivent 429 et réessaient.
- Trace de débogage de l'assistant active par défaut (`ARPENT_ASSISTANT_TRACE`), qui
  écrit questions, réponses et résultats d'outils dans les journaux : la couper par
  défaut ?
- Jetons d'invitation et de réinitialisation dans le chemin des liens (historique du
  navigateur) : les déplacer demande de toucher au front.
- Communes : garder les quatre commits dans une seule PR ; développer « St » en
  « Saint » pour tous les outils.
