# Suivi du chantier « montée en charge » (au 2026-12-29)

Note de reprise, sur la branche de session seulement : elle ne se fusionne pas.
Elle dit où en est chaque branche `claude/…` poussée pour sauvegarde, ce qui a été
relu et vérifié par la session principale, et ce qui reste ouvert. Aucune PR n'est
ouverte ; aucune de ces branches n'a passé `scripts/verify.py` complet ni la mutation
(`scripts/mutate_diff.py`), qui viennent après l'accord du propriétaire.

Toutes les branches partent de `main` à `afdd64d`. Le 28 décembre, la limite d'usage a
arrêté six sous-agents en plein travail ; ils ont été relancés le 29, chacun là où il
s'était arrêté, avec la consigne de pousser après chaque commit.

## Branches

| Branche | Sujet | État |
|---|---|---|
| `claude/recherche-plein-texte` | Mots-clés par index FTS5 au lieu d'un balayage regex | Relue, vérifiée. Attend l'accord pour la PR. |
| `claude/api-multi-processus-redis` | Plusieurs processus API, limites et caches partagés dans Redis (optionnel, `ARPENT_REDIS_URL`) | Relue, vérifiée, correctifs `take()` compris. |
| `claude/clickhouse-lot-1` | Cellules de la carte lues dans ClickHouse (optionnel) + `docs/PLAN-CLICKHOUSE.md` | Relue, vérifiée. Recommandation : garder en réserve, ne pas fusionner maintenant. |
| `claude/duckdb-curseurs` | Lectures DuckDB en parallèle, un curseur par lecture | Agent terminé (`0763bfe`). Relue en entier. Essai indépendant : carte + lectures de référence + lectures imbriquées pendant 6 remplacements du fichier, aucune erreur ni blocage sur la branche ; sur `main` le même essai lève `database with name "lbc" already exists`. Suite des fichiers concernés : en cours de passage. |
| `claude/chat-une-reponse-a-la-fois` | Une seule réponse en cours par conversation (index unique partiel) | Agent terminé (`47df032`). Relue et vérifiée : les 10 tests de course échouent sur `8c479c6` et passent sur la branche ; 16 tests Postgres passés en série, 502 passés sur SQLite (18 fichiers). Les 2 échecs vus plus tôt venaient d'un lancement `-n 3` contre une seule base Postgres. |
| `claude/communes-ligatures` | Une seule clé de nom de commune (« œ », tirets, apostrophes) | Six commits de plus (`6705b31`) relus. `dvf_named` : 3,7 ms en régime contre 15,6 ms sur `main` (premier appel 292 ms), remplacement du fichier vérifié. Trois des quatre défauts voisins corrigés (relus, pas réessayés par moi). Agent relancé : le libellé de ville à code postal (« Nantes 44000 ») côté DuckDB, à reproduire d'abord. |
| `claude/journaux-url-sortantes` | Les journaux ne gardent plus identifiants, paramètres ni jetons d'une URL | Agent terminé (`e497cd1`). Relue et vérifiée : 0 secret sur 9 ; 50 716 formes adverses de 64 000 caractères, la plus lente 35 ms, aucune quadratique ; 0 fuite sur 60 000 lignes coupées ; requête de 60 Ko 88 ms et `/healthz` 120 ms sous charge (2 397 et 8 685 ms avec le premier jet) ; 158 tests passés. |
| `claude/dvf-tables-rangees` | Tables `dvf_h3` et `dvf` triées à la construction | Agent relancé, non relue. |
| `claude/avertissement-vente-stocke` | `scoring.sale_warning` recalculé pour chaque annonce de chaque réponse | Agent terminé (`3cd0f14`). Relue et vérifiée : 1 200 000 comparaisons avec `sale_warning` de `main`, 0 écart ; 3 000 ventes ordinaires 148,6 ms → 1,4 ms ; 332 tests passés. Pas de version de schéma. |

Ajoutée le 29 : `claude/vente-comparable-espaces` (agent en cours), pour l'écart entre
`data.comparable_sql()` (RE2, `\s` ASCII) et `scoring.sale_warning` (Python) sur les
espaces insécables.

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
- **`logs.scrub` quadratique** : corrigé et vérifié le 29 (voir le tableau).
- **Numéro de menace T29** pris par deux branches (Redis et journaux) dans
  `docs/THREAT_MODEL.md` : la seconde fusionnée passe en T30.
- **Conflits de fusion connus** : Redis × ClickHouse sur neuf fichiers
  (`.github/workflows/ci.yml`, `deploy/compose.yml`, `scripts/verify.py`,
  `tests/test_verify.py`, `tests/conftest.py`, `pyproject.toml`, trois docs) ;
  communes × ClickHouse sur `arpent/web/data.py`. `SCHEMA_VERSION` de `arpent/store.py`
  passe à 13 dans la branche recherche : toute autre branche qui migre le schéma est à
  renuméroter.
- **Signalés par l'agent des communes, confiés au même agent dans la même branche** : une ville
  tapée autrement que le libellé du site renvoie 0 annonce depuis le cache
  (`arpent/freshness.py`) ; `store.query_cohort_immo` compare avec `LOWER` de SQLite,
  ASCII seulement (« épinal » ne trouve pas « Épinal ») ; filtre `city` des voitures
  sensible à « œ » et aux tirets ; `rental_yield(city=…)` compte les homonymes d'autres
  départements. S'y ajoute un écart entre `commune_key` (Python) et `commune_sql`
  (DuckDB) sur l'espace insécable.
- **Branche chat × branche Redis** : aucun conflit de lignes, mais un refus tardif de
  quota (levé par `begin` ou `enqueue`) sort du `try` où la branche Redis rend la
  tentative (`give_back`) : à raccorder à la fusion de la seconde.

## Décisions qui reviennent au propriétaire

- Communes homonymes (`rental_yield(city=…)`, `price_history`) : répondre « N communes
  s'appellent X » au lieu d'un chiffre mélangé ; change la forme d'une réponse d'outil.
- `scoring.text_penalties` pèse trois fois plus que `sale_warning` dans la liste notée ;
  le stocker à l'indexation demande une colonne et une version de schéma.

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
