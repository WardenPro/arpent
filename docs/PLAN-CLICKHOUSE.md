# Plan — ClickHouse comme second moteur du modèle de lecture

## L'essentiel (au 2026-12-28)

**À cette taille de données, ClickHouse n'est pas plus rapide qu'un DuckDB
dont les tables sont rangées.** Il va plus vite que le DuckDB d'aujourd'hui,
et les mesures montrent pourquoi : `build_h3.py` et `build_dvf.py` laissent
leurs lignes dans l'ordre où elles sortent. DuckDB parcourt donc toute la
grille à chaque vue de carte (11 blocs de lignes sur 11 ; l'index
`dvf_h3_res_bbox` n'est pas utilisé, `EXPLAIN ANALYZE` montre un parcours
séquentiel) et une bonne part de `dvf` à chaque question sur un quartier.
ClickHouse, lui, a été chargé avec une clé de tri. Donnez le même rangement à
DuckDB (un `ORDER BY` à la construction) et il passe devant, sans second
service :

| Requête, à 16 clients | DuckDB aujourd'hui | ClickHouse | DuckDB, lignes triées |
|---|---:|---:|---:|
| Cellules de la carte (`dvf_h3`) | 32 à 35 req/s, p50 190 à 230 ms | 100 req/s, p50 104 ms | **166 req/s, p50 63 ms** |
| Ventes autour d'un point (`dvf`) | 56 req/s, p50 277 ms | 79 req/s, p50 193 ms | **155 req/s, p50 93 ms** |

Et le coût en CPU d'une vue de carte, que la charge de la machine brouille
peu : 24,8 ms pour DuckDB aujourd'hui, 11,4 ms pour ClickHouse (serveur
et client), **5,6 ms pour DuckDB trié**. Détail, commandes et réserves dans
« Mesures ».

**Ce que cela change au plan.** La première chose à faire n'est pas un lot
ClickHouse : c'est le lot 0, trier les deux tables dans DuckDB. Le reste du
plan décrit comment continuer avec ClickHouse *si* un besoin apparaît que
DuckDB ne couvre pas ; aucun n'a été mesuré.

| Lot | Contenu | État |
|---|---|---|
| 0 | **Hors ClickHouse** : ranger `dvf_h3` par `(res, cell)` et `dvf` par lieu dans les scripts de construction | à faire d'abord ; le gain mesuré est là |
| 1 | La couture, le chargeur, une première requête (cellules de ventes de la carte), le profil de déploiement, les tests en CI, les mesures | fait, sur la branche `claude/clickhouse-lot-1` |
| 2 | Tenir ClickHouse à jour et le rendre visible : chargement par le worker, métriques, smoke | en attente d'un besoin |
| 3 | Les autres lectures de `dvf_h3` | en attente |
| 4 | La table `dvf` et les ventes autour d'un point | en attente |
| 5 | Le reste de `dvf`, les sections cadastrales | en attente |
| 6 | Une copie des annonces pour les agrégats | à décider après mesure en production |
| 7 | Copie incrémentale des annonces, lectures de listes | seulement si le lot 6 tient ses promesses |

**Quand rouvrir la question.** ClickHouse redevient intéressant si l'une de
ces conditions se présente, et il faudra alors refaire les mesures avec les
tables DuckDB triées :

- le site doit tourner sur plusieurs processus ou plusieurs machines qui
  partagent le même modèle de lecture (aujourd'hui un seul processus, et
  `WEB_CONCURRENCY` > 1 est refusé) ;
- les données grossissent d'un ordre de grandeur (autres pays, historique
  des annonces conservé sur des années) ;
- les agrégats sur les annonces deviennent le goulot, et une copie en
  colonnes dans DuckDB ne suffit pas (voir « Les annonces »).

**Ce que le lot 1 vaut quand même.** Sans `ARPENT_CLICKHOUSE_URL`, aucune
ligne de ClickHouse ne s'exécute : le fusionner ne change rien au site, sauf
le tri des cellules à égalité (plus bas). Il coûte environ 450 lignes de code
à garder, leurs tests, et un service ClickHouse dans le job d'intégration de
la CI. Le fusionner dormant, ou garder la branche pour le jour où la question
se rouvre, est une décision qui revient au propriétaire.

## Le principe

ClickHouse est **facultatif**, comme Postgres l'est pour la base
applicative :

- `ARPENT_CLICKHOUSE_URL` absente : DuckDB répond à tout, exactement comme
  avant. La démo, le MCP local et les tests n'ont besoin de rien.
- présente : les requêtes portées sont lues dans ClickHouse, les autres
  restent sur DuckDB.

Pas de couche d'abstraction de dialecte SQL : chaque requête portée a deux
textes, écrits à la main, derrière une couture étroite. Un test les tient
égaux : mêmes lignes, mêmes valeurs, même ordre, sur un vrai serveur.

DuckDB reste la source : `dvf.duckdb` est construit par `arpent-init` comme
aujourd'hui, et ClickHouse est chargé depuis lui. ClickHouse ne contient
rien qu'on ne sache refaire.

## Ce que le lot 1 livre

| Pièce | Où | Ce qu'elle fait |
|---|---|---|
| Client | `arpent/clickhouse/client.py` | L'interface HTTP de ClickHouse par `httpx`, déjà une dépendance : rien à installer. Valeurs liées côté serveur (`{nom:Type}`), identifiants en en-têtes, délais bornés (2 s pour se connecter, 10 s pour lire). L'URL et le mot de passe ne sortent ni dans un log, ni dans une exception, ni dans un `repr`. |
| Couture | `clickhouse.read(nom, portée, repli)` | Sans la variable : appelle le repli (DuckDB) et rien d'autre. Avec : appelle la version portée ; si ClickHouse échoue, appelle le repli et n'y revient qu'au bout de 30 s (une ligne de log par période). Une panne de réseau met toutes les requêtes en repli, une erreur de requête seulement celle-là. |
| Tables | `arpent/clickhouse/tables.py` | Une entrée par table : son DDL ClickHouse et le `SELECT` DuckDB qui l'exporte. |
| Chargeur | `python -m arpent.clickhouse.load` | Exporte en Parquet, charge dans `<table>_next`, compte, fusionne, échange d'un bloc (`EXCHANGE TABLES`). Idempotent (empreinte du contenu dans `arpent_loads`). Un échec laisse la table lue intacte. |
| Première requête | `arpent/clickhouse/cells.py`, `arpent/web/data.py:cells` | Les cellules de ventes de la carte. |
| Déploiement | `deploy/compose.yml`, profil `clickhouse` | Voir [EXPLOITATION](EXPLOITATION.md), « ClickHouse », et [THREAT_MODEL](THREAT_MODEL.md), T29. |
| Tests | `tests/test_clickhouse_*.py` | Client et couture sans serveur (partout, mutation comprise) ; chargeur et équivalence sur un vrai serveur (job `integration`). |
| Mesures | `perf/bench_cells.py`, `perf/probe_dvf_box.py`, `perf/synthetic_dvf.py` | Voir « Mesures ». |

**Un changement de comportement, hors ClickHouse.** La requête des cellules
triait par `n DESC` puis coupait à 4 000 : entre deux cellules au même nombre
de ventes, celle qui restait dépendait du moteur. Elle trie maintenant par
`n DESC`, puis par identifiant de cellule, dans DuckDB aussi : sans cela,
deux moteurs ne peuvent pas rendre les mêmes lignes. Une vue qui dépasse
4 000 cellules peut donc garder d'autres cellules à égalité qu'avant.

## Mesures

Tout est reproductible avec les scripts de `perf/`. La machine : 4 cœurs,
15 Go, ClickHouse 25.8.33.6 dans Docker **sur la même machine que les
clients** (ils se partagent les 4 cœurs), DuckDB 2.0.0. D'autres travaux
tournaient sur la machine pendant les mesures (charge moyenne entre 10 et 50
pour 4 cœurs) : les valeurs absolues sont pessimistes et bruitées, les écarts
entre moteurs se retrouvent d'un passage à l'autre.

Les données : aucune base de production n'était disponible. `perf/synthetic_dvf.py`
génère 4 millions de ventes autour de 6 000 communes, puis la vraie
`build_h3.py` en tire la grille : 1 143 351 cellules, dont 626 813 à la
résolution 10 (environ 632 000 en production, d'après le relevé donné en
entrée de ce lot).

```bash
.venv/bin/python perf/synthetic_dvf.py /tmp/bench/dvf.duckdb
docker run --rm -d --name arpent-ch -p 127.0.0.1:8123:8123 -e CLICKHOUSE_USER=arpent -e CLICKHOUSE_PASSWORD=arpent -e CLICKHOUSE_DB=arpent clickhouse/clickhouse-server:25.8@sha256:0152dd511befe6a2c2ef53e930726179669b08116da78500b37c51c96ff5ee77
export ARPENT_CLICKHOUSE_URL=http://arpent:arpent@127.0.0.1:8123/arpent
.venv/bin/python perf/bench_cells.py --dvf /tmp/bench/dvf.duckdb --clients 1,4,16,32 --seconds 8 --views 400 --mode threads
.venv/bin/python perf/bench_cells.py --dvf /tmp/bench/dvf.duckdb --clients 1,4,16,32 --seconds 8 --views 400 --mode processes
.venv/bin/python perf/probe_dvf_box.py --dvf /tmp/bench/dvf.duckdb
```

### La requête portée : les cellules de la carte

400 vues de carte de 1440 × 900, centrées sur des cellules qui ont des
ventes, aux zooms d'une session (surtout la ville et ses rues, parfois la
région ou le pays) : 525 cellules par vue en moyenne, 3 390 au plus. Le
script vérifie d'abord que tous les moteurs rendent les mêmes lignes pour les
400 vues, puis mesure la lecture seule (pas l'assemblage du GeoJSON, identique
pour tous).

Ce que chaque ligne mesure :

- `duckdb-wkt-verrou` : DuckDB sur une copie de la grille qui stocke le
  contour, comme la table ClickHouse, avec une connexion et un verrou : **la
  meilleure estimation du site d'aujourd'hui**.
- `duckdb-wkt` : la même copie, un curseur par client : **la meilleure
  estimation de DuckDB une fois le verrou de `duck.query` remplacé** (chantier
  en cours par ailleurs).
- `duckdb-wkt-trie` : la même copie, ses lignes rangées par `(res, cell)` au
  lieu de l'ordre où `build_h3.py` les laisse : **ce que donnerait DuckDB avec
  le rangement que la table ClickHouse a reçu**.
- `clickhouse` : `clickhouse.cells.sales_cells`, par HTTP.
- `duckdb` et `duckdb-curseur` : `data._sales_cells` tel que le site l'appelle,
  avec et sans verrou. **Faussées ici** : sans réseau, l'extension DuckDB `h3`
  n'est pas installable, et le contour de chaque cellule est calculé par un
  substitut Python (`tests/h3_shim.py`), bien plus lent que l'extension. Elles
  sont données pour mémoire.

Un seul processus, les clients en fils d'exécution (`--mode threads`), comme
l'API sert ses requêtes :

| moteur | clients | requêtes/s | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|---:|
| duckdb-wkt-verrou (aujourd'hui) | 1 | 34 | 22,6 | 67,0 | 72,7 |
| duckdb-wkt (sans le verrou) | 1 | 39 | 19,9 | 55,9 | 69,5 |
| clickhouse | 1 | 75 | 8,9 | 40,3 | 48,3 |
| **duckdb-wkt-trie** | 1 | **147** | **4,8** | 19,1 | 27,0 |
| duckdb-wkt-verrou | 4 | 27 | 107,6 | 192,2 | 216,3 |
| duckdb-wkt | 4 | 40 | 72,0 | 172,0 | 221,4 |
| clickhouse | 4 | 73 | 38,9 | 127,0 | 175,4 |
| **duckdb-wkt-trie** | 4 | **143** | **21,9** | 69,8 | 95,9 |
| duckdb-wkt-verrou | 16 | 32 | 233,4 | 378,5 | 428,7 |
| duckdb-wkt | 16 | 35 | 185,7 | 501,1 | 694,7 |
| clickhouse | 16 | 100 | 104,4 | 248,0 | 334,7 |
| **duckdb-wkt-trie** | 16 | **166** | **63,2** | 218,6 | 306,3 |
| duckdb-wkt-verrou | 32 | 23 | 503,7 | 849,6 | 878,1 |
| duckdb-wkt | 32 | 41 | 270,8 | 970,6 | 1 465,3 |
| clickhouse | 32 | 87 | 158,7 | 515,0 | 772,5 |
| **duckdb-wkt-trie** | 32 | **232** | **94,4** | 253,5 | 358,1 |

Pour mémoire, les deux lignes faussées par le substitut Python : `duckdb`
26, 21, 7 et 8 requêtes/s à 1, 4, 16 et 32 clients ; `duckdb-curseur` 26, 18,
9 et 11.

Le coût en CPU d'une requête (un client, les 400 vues trois fois), que la
charge de la machine brouille bien moins que les latences :

| moteur | ce processus (ms) | serveur ClickHouse (ms) | total (ms) |
|---|---:|---:|---:|
| duckdb-wkt-verrou | 24,91 | — | 24,91 |
| duckdb-wkt | 24,76 | — | 24,76 |
| clickhouse | 3,21 | 8,14 | 11,35 |
| **duckdb-wkt-trie** | 5,56 | — | **5,56** |

Un processus par client (`--mode processes`), chacun avec sa connexion
DuckDB : les moteurs sans le verrou global de Python entre eux. Ce n'est pas
ainsi que le site tourne, mais c'est le cas le plus favorable à ClickHouse :

| moteur | clients | requêtes/s | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|---:|
| duckdb-wkt | 1 | 38 | 21,2 | 57,5 | 78,8 |
| clickhouse | 1 | 64 | 10,2 | 45,7 | 76,4 |
| **duckdb-wkt-trie** | 1 | **161** | **4,3** | 15,9 | 23,5 |
| duckdb-wkt | 4 | 51 | 62,6 | 190,6 | 264,8 |
| clickhouse | 4 | 123 | 25,6 | 85,5 | 128,1 |
| **duckdb-wkt-trie** | 4 | **219** | **13,3** | 53,0 | 88,6 |
| duckdb-wkt | 16 | 81 | 161,9 | 542,7 | 743,4 |
| clickhouse | 16 | 179 | 77,0 | 211,2 | 308,9 |
| **duckdb-wkt-trie** | 16 | **303** | **32,0** | 187,0 | 316,8 |
| duckdb-wkt | 32 | 136 | 189,0 | 681,2 | 978,6 |
| clickhouse | 32 | 281 | 92,8 | 277,4 | 395,1 |
| **duckdb-wkt-trie** | 32 | **492** | **28,6** | 239,0 | 474,7 |

Lecture :

- **Contre le DuckDB d'aujourd'hui, ClickHouse gagne** : 2 à 4 fois le débit
  selon la charge, et la moitié du CPU par requête. Deux passages
  précédents, sans la ligne triée, donnaient le même sens (à 16 clients :
  126 et 157 requêtes/s pour ClickHouse, 89 et 92 pour `duckdb-wkt`).
- **Contre DuckDB trié, ClickHouse perd** à tous les paliers : la moitié du
  débit environ, et le double du CPU. Ce que ClickHouse apportait venait de
  sa clé de tri, pas du moteur ; à cette taille, le reste (HTTP, JSON, un
  second processus) coûte plus qu'il ne rapporte.
- **Retirer le verrou de `duck.query` ne suffit pas** : `duckdb-wkt` fait à
  peine mieux que `duckdb-wkt-verrou`, parce que chaque requête parcourt
  toute la table et occupe déjà les cœurs. Trié, le même DuckDB sans verrou
  monte à 232 requêtes/s.
- À un seul client sur une machine au calme, l'écart entre ClickHouse et le
  DuckDB d'aujourd'hui est moins net que dans ce tableau : un passage plus
  tôt, machine moins chargée et table ClickHouse moins bien réglée, donnait
  7,5 ms de médiane pour `duckdb-wkt` et 12,9 pour ClickHouse.

### La table `dvf` : les ventes autour d'un point

Ce n'est pas un portage, c'est un sondage pour ordonner les lots.
`perf/probe_dvf_box.py` copie les 4 millions de ventes dans une table
ClickHouse d'essai et pose aux deux moteurs une réduction de
`market.yearly_prices` : les ventes d'un rectangle d'environ 4 km sur 4, une
seule par mutation (fenêtre `count(*) OVER`), médiane par année. 200 zones,
1 028 ventes retenues par zone en moyenne.

Il vérifie d'abord deux choses dont dépendent les lots suivants :

- **les deux moteurs rendent les mêmes années, les mêmes comptes et les mêmes
  médianes** sur les 200 zones (`median` de DuckDB = `quantileExactInclusive(0.5)`
  de ClickHouse, voir « Écarts ») ;
- **`geoToH3` de ClickHouse range chaque vente dans la cellule où DuckDB l'a
  rangée** : la grille recalculée par ClickHouse à partir des ventes a les
  1 143 351 cellules de `dvf_h3`, aux mêmes résolutions, avec les mêmes
  comptes. Zéro écart. (Côté DuckDB, c'est la bibliothèque H3 4.x du
  substitut de test ; l'extension `h3` de production s'appuie sur la même
  bibliothèque d'Uber, mais n'a pas pu être essayée ici.)

| moteur | clients | requêtes/s | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| DuckDB, ventes sans ordre | 1 | 25 | 39,5 | 54,3 |
| DuckDB, ventes par année puis par carré de 1° | 1 | 37 | 26,4 | 41,7 |
| ClickHouse, triée sur la cellule H3 de résolution 7 | 1 | 54 | 17,0 | 31,8 |
| **DuckDB, ventes par carré de 0,1°** | 1 | **123** | **7,2** | 13,9 |
| DuckDB, ventes sans ordre | 16 | 33 | 386,2 | 652,9 |
| DuckDB, ventes par année puis par carré de 1° | 16 | 56 | 276,9 | 457,0 |
| ClickHouse | 16 | 79 | 193,1 | 343,6 |
| **DuckDB, ventes par carré de 0,1°** | 16 | **155** | **92,9** | 217,9 |

Trois rangements côté DuckDB, parce que le fichier généré range ses ventes
au hasard, ce que la vraie base ne fait pas :

- « sans ordre » : le fichier généré tel quel, le pire cas pour DuckDB ;
- « par année puis par carré de 1° » : imite la vraie base, chargée une année
  après l'autre, un département après l'autre. **C'est la ligne « DuckDB
  aujourd'hui »** ;
- « par carré de 0,1° » : les ventes rangées par lieu, environ 10 km de côté.
  **C'est DuckDB avec le rangement donné à ClickHouse.**

Lecture : la même que pour la carte. ClickHouse fait 1,5 fois mieux que le
DuckDB d'aujourd'hui, et DuckDB rangé par lieu fait 2 fois mieux que
ClickHouse. La table d'essai ClickHouse n'a pas reçu les réglages fins de
`dvf_h3` (partie compacte) ; ils ont rapporté un facteur 2 sur la carte, ce
qui la mettrait au mieux à égalité.

### Ce que les mesures ne disent pas

- Rien sur les annonces (`lbc.listings`) : aucune base d'annonces de taille
  réelle n'était disponible. DuckDB les lit à travers le fichier SQLite, ligne
  à ligne ; c'est probablement là que le modèle de lecture coûte le plus, et
  c'est à mesurer en production avant le lot 6 (commande au lot 6).
- Rien sur un ClickHouse à 2 Go et 2 CPU aux côtés du site : le serveur
  mesuré n'était pas plafonné. Le profil de déploiement, lui, a été démarré
  et chargé avec ses plafonds, sans être mesuré.
- Rien sur DuckDB avec la vraie extension `h3`, ni sur la vraie base : le
  gain du tri est mesuré sur des données générées, où les lignes sont dans
  l'ordre d'un `GROUP BY` comme en production (pour `dvf_h3`) ou imitent
  l'ordre de chargement (pour `dvf`). L'ordre de grandeur devrait tenir, le
  chiffre exact est à relever en production après le lot 0.
- Rien sur une machine au calme : voir plus haut.

## Inventaire des requêtes

Une centaine de fonctions lancent du SQL sur le modèle de lecture, dans 28
modules (98 relevées par un script sur les appels `duck.query`, `_dvf_query`
et `.execute`, dont quelques faux positifs). Elles se rangent par table lue, et c'est la table qui décide du
lot : une requête ne peut passer à ClickHouse que si toutes ses tables y
sont.

| Module · fonctions | Tables | Ce qui est propre à DuckDB | Destination |
|---|---|---|---|
| `web/data.py` · `cells` | `dvf_h3` | `h3_cell_to_boundary_wkt` | **lot 1, fait** |
| `web/data.py` · `communes`, `cell_stack`, `_dvf_summary` | `dvf_h3` | `ILIKE`, `strip_accents`, `any_value`, `::BIGINT`, `VALUES`, `h3_latlng_to_cell` | lot 3 |
| `tools/map_communes.py` · `communes`, `_sale_communes`, `overview` | `dvf_h3` | `h3_cell_to_boundary_wkt`, `FILTER`, `any_value`, `list()`, `substr`, `::BIGINT` | lot 3 |
| `yields.py` · `_commune_cells` | `dvf_h3` | — | lot 3 |
| `market.py` · `zone_prices`, `yearly_prices`, `_query`, `local_markets_sync` | `dvf` | fenêtres (`count(*) OVER`, `row_number`), `FILTER`, `median`, `quantile_cont`, jointure sur `VALUES`, `ILIKE`, `::DOUBLE` | lot 4 |
| `web/data.py` · `nearby_sales`, `cell` | `dvf`, `dvf_h3` | fenêtre, `median`, `h3_latlng_to_cell`, `::UBIGINT`, `::VARCHAR` | lot 4 |
| `yields.py` · `_commune_name`, `_commune_sales` | `dvf` | fenêtre, `median`, `quantile_cont`, `ILIKE`, `strip_accents`, `any_value` | lot 5 |
| `tools/map_zones.py` · `commune_prices`, `_commune`, `_section` | `dvf`, `dvf_sections`, `dvf_sections_year`, `cadastre_sections` | fenêtre, `median`, `quantile_cont`, `any_value` | lot 5 |
| `tools/price_history.py` · `resolve`, `_quarters`, `_neighbours` | `dvf` | `GROUP BY ALL`, `year()`, fenêtre, `median`, `strip_accents`, `any_value` | lot 5 |
| `tools/map_building.py` · `dvf_block`, `_section_median` | `dvf`, `dvf_sections`, `cadastre_sections` | `bool_and`, `string_agg`, `year()`, `FILTER`, `median` | lot 5 |
| `tools/map_sections.py` · `sections` | `cadastre_sections`, `dvf_sections` | — | lot 5 |
| `opendata.py` · `_dvf_query` (outils MCP `dvf`, `dvf_stats`) | `dvf` | sa propre connexion | lot 5, à relire d'abord |
| `web/data.py` · `listing_cells`, `cell_rent`, `listing_cell` | `lbc.listings` | `h3_latlng_to_cell`, `h3_cell_to_boundary_wkt`, `h3_cell_to_lat`/`lng`, `median`, `quantile_cont`, `mode`, `HAVING`, `strip_accents`, `strpos`, `ILIKE` | lot 6 |
| `yields.py` · `cell_yields`, `commune_yield` | `dvf_h3` ⋈ `lbc.listings` | les mêmes, plus `FILTER` | lot 6 |
| `tools/map_communes.py` · `_rent_cells`, `_rent_stats`, `place`, `_ads`, `_department_ads` | `lbc.listings`, `dvf_h3` | `h3_*`, `EXCLUDE`, `row_number`, `mode`, `unnest`, `substr` | lot 6 |
| `rents.py` · `_premium_bands` ; `dossier.py` · `_asking_12m` | `lbc.listings` | `FILTER`, `HAVING`, `median` | lot 6 |
| `web/data.py` · `listings` ; `tools/map_communes.py` · `listings` ; `rent_market.py` · `_place`, `_comparables` | `lbc.listings` | `regexp_matches`, `regexp_replace`, `strip_accents`, `strpos`, `NULLS LAST`, `::UBIGINT` | lot 7, ou jamais |
| `tools/cache_search.py` (13 fonctions : recherche, fiche, photos, textes, historique de prix) | `lbc.listings`, `lbc.price_history` | `FILTER`, `median`, `list()`, `extract`, `duckdb_columns()` | **reste** |
| `web/data.py` · `listing` ; `tools/environs.py`, `listing_budget.py`, `listing_offer.py` · `locate` ; `dossier.py` · `_cached_listings` | `lbc.listings` | — | **reste** |
| `worker/alerts.py` · `new_listings`, `price_drops` | `lbc.listings`, `lbc.price_cuts` | — | **reste** |
| `coverage.py` (5 fonctions, page d'administration) | `lbc.listings`, `lbc.area_sweeps`, `dvf_h3` | `FILTER`, `greatest`, `median`, `unnest`, `any_value` | **reste** |
| `web/data.py` · `car_summary` ; `web/ranking.py` · `car_pool`, `comparable_cars` | `lbc.listings` | `strip_accents`, `quantile_cont`, `count(DISTINCT)` | **reste** (voitures désactivées) |
| `rents.py` · `_available`, `resolve`, `_row` ; `property_tax.py` (3) ; `living.py` (4) ; `tools/map_pois.py` · `pois` ; `tools/map_reference.py` (3) ; `tools/environs.py` · `local_places` | `ref_rents`, `ref_property_tax*`, `ref_living*`, `ref_mafrance`, `ref_hospitals`, `ref_schools`, `ref_stations`, `ref_places` | `duckdb_tables()`, `strip_accents`, `rank() OVER`, `strftime`, `haversine`, `UNION`, `list()`, `unnest`, `starts_with`, `greatest` | **reste** |
| `tools/query_parse.py` · `_communes` | `dvf_h3` ∪ `lbc.listings` | `UNION`, `unnest` | **reste** |
| `insee.py`, `proximity.py` (index et rattrapages), `bootstrap.py`, `opendata.py` · `_datasets`, `dvf_db_info` | `dvf`, `ref_*`, `arpent_datasets`, écriture dans `listings` | `information_schema`, `duckdb_tables()` | **reste** |

### Ce qui reste sur DuckDB, et pourquoi

- **La construction des données de référence** (`arpent-init`, les scripts de
  `docker/dvf/`) : DuckDB lit les CSV d'Etalab, agrège, écrit un fichier. Il
  reste la source ; ClickHouse en est une copie.
- **Tout ce qui lit une annonce par son identifiant, cherche dans les textes
  ou alerte** : la vérité est dans `listings.db`, qui change à chaque
  indexation. Ces lectures veulent la dernière valeur (un prix qui vient de
  baisser, une annonce qui vient de partir), pas une copie d'il y a un quart
  d'heure ; et la recherche plein texte est un chantier SQLite en cours par
  ailleurs.
- **Les petites tables de référence** (`ref_*` : une ligne par commune, par
  école, par gare). Quelques dizaines de milliers de lignes lues par clé :
  rien à gagner, et autant de tables à charger et à tenir égales.
- **La page d'administration** (`coverage.py`) : rare, un seul lecteur.
- **Les voitures**, désactivées par défaut (`ARPENT_CARS`).
- **La démo, le MCP local, les tests** : pas de ClickHouse, donc DuckDB pour
  tout, pour toujours. C'est la conséquence du principe : la version DuckDB de
  chaque requête portée ne disparaît jamais.

## Écarts entre DuckDB et ClickHouse

Tous mesurés sur ClickHouse 25.8.33.6 et DuckDB 2.0.0. La colonne de droite
dit ce que doit faire un portage ; « piège » marque les écarts qui ne
lèvent aucune erreur.

| DuckDB | ClickHouse | Écart mesuré | Dans un portage |
|---|---|---|---|
| `median(x)`, `quantile_cont(x, q)` | `quantileExactInclusive(q)(x)` | Mêmes valeurs (interpolation linéaire). **Piège** : `median(x)` existe dans ClickHouse et est approché ; `quantileExact(0.5)` rend la valeur haute du milieu (3 pour 1, 2, 3, 10, où DuckDB rend 2,5). | toujours `quantileExactInclusive` |
| agrégat sur zéro ligne → `NULL` | `sum` → 0, `max` → 0, `avg` et quantiles → `nan` sur une colonne non `Nullable` ; `NULL` sur une colonne `Nullable` | **Piège** | colonnes `Nullable` partout où DuckDB a des `NULL` (c'est la règle de `tables.py`) ; sinon `-OrNull` |
| `round(2.5)` = 3, `round(0.125, 2)` = 0,13 | `round(2.5)` = 2, `round(0.125, 2)` = 0,12 (arrondi au pair sur les flottants) | **Piège** | arrondir en Python, ou passer par un décimal : `round(toDecimal64(0.125, 3), 2)` = 0,13 |
| `x::INTEGER` arrondit (7,9 → 8) | `toInt32(7.9)` tronque (7) | **Piège** | `toInt32(round(x))`, en tenant compte de la ligne du dessus |
| `1/0`, `0/0` → `inf`, `nan` | pareil, mais la sortie JSON les écrit `null` | Le client rend `None` où DuckDB rend `inf` ou `nan` | ne pas diviser sans garde ; le test d'équivalence le voit |
| `NaN` trié en premier en `DESC` | `NaN` trié en dernier | **Piège** sur un tri par ratio | filtrer les `NaN` avant de trier |
| `NULLS LAST` par défaut dans les deux sens | pareil | aucun | — |
| chaînes comparées octet par octet | pareil | aucun | — |
| égalités d'un `ORDER BY … LIMIT` : ordre du moteur | pareil, mais pas le même | **Piège** : deux moteurs gardent des lignes différentes | toujours un dernier critère unique (fait pour `cells`) |
| `ORDER BY cell` après `toString(cell) AS cell` | trie sur l'alias, donc comme du texte | **Piège** | nommer la colonne : `ORDER BY dvf_h3.cell` |
| `lower(x)`, `upper(x)` : Unicode | ASCII seulement | **Piège** (« É » reste « É ») | `lowerUTF8`, `upperUTF8` |
| `ILIKE` : insensible à la casse, pas aux accents | pareil | aucun | — |
| `strip_accents(x)` | n'existe pas (`removeDiacritics` non plus en 25.8) | `replaceRegexpAll(normalizeUTF8NFD(x), '\\p{M}', '')` rend la même chose sur l'échantillon essayé (les deux laissent Œ, ß, ø, Ł) | cette expression, et un test sur les vrais noms de communes |
| `strpos(a, b)` compte en caractères | `position(a, b)` compte en octets ; `positionUTF8` en caractères | **Piège** : « chaud » dans « été chaud » est en 5 pour DuckDB et `positionUTF8`, en 7 pour `position` | `positionUTF8` |
| `regexp_matches`, `regexp_replace` | `match`, `replaceRegexpAll` / `replaceRegexpOne` | RE2 des deux côtés ; l'option de casse s'écrit `(?i)` dans le motif | — |
| `concat_ws(s, a, NULL, b)` saute le `NULL` | rend `NULL` | **Piège** | `arrayStringConcat(arrayFilter(x -> x IS NOT NULL, [a, b]), s)` |
| `any_value(x)` | `any(x)` | les deux sautent les `NULL` ; la ligne choisie dépend du moteur | n'employer que là où le groupe n'a qu'une valeur ; sinon `min`/`max` |
| `list(x)` garde les `NULL` | `groupArray(x)` les saute | **Piège** | `groupArray(tuple(x))`, qui les garde |
| `mode(x ORDER BY x)` | pas d'équivalent exact (`topK` est approché) | à écrire à la main ; et `mode(x)` sans ordre rend, à égalité, une valeur au choix du moteur | sous-requête `GROUP BY x`, puis `argMax(x, (n, -x))` : la plus fréquente, la plus petite à égalité, comme `mode(x ORDER BY x)` |
| `count(*) FILTER (WHERE c)`, `median(x) FILTER (WHERE c)` | `countIf(c)`, `quantileExactInclusiveIf(q)(x, c)` | mêmes valeurs | suffixe `-If` |
| `count(*)` → `BIGINT` | `count()` → `UInt64` | type Python identique (`int`) | — |
| fenêtres (`count(*) OVER (PARTITION BY …)`) | pareil | mêmes valeurs sur l'essai `dvf` ; les `NULL` d'un `PARTITION BY` se regroupent dans les deux. `row_number` et `rank` non comparés | — |
| `JOIN (VALUES (5), (6)) AS r(res)` | `values('res UInt8', 5, 6)`, ou `arrayJoin([5, 6])` | syntaxe | — |
| `greatest`, `least` ignorent les `NULL` | pareil | aucun | — |
| `h3_latlng_to_cell(lat, lng, res)` | `geoToH3(lat, lon, res)` | Mêmes cellules (1 143 351 sur 1 143 351). **Piège** : l'ordre des arguments de `geoToH3` dépend du réglage `geotoh3_argument_order` (`lat_lon` par défaut en 25.8, longitude d'abord dans d'anciennes versions) ; à l'envers, aucune erreur, d'autres cellules | écrire `SETTINGS geotoh3_argument_order = 'lat_lon'` dans la requête, et garder le test |
| `h3_cell_to_boundary_wkt(cell)` | `h3ToGeoBoundary(cell)` rend un tableau de (lat, lon) | pas de WKT, et rien ne garantit le même texte au dernier chiffre | contour calculé par DuckDB à l'export et stocké (fait pour `dvf_h3`) |
| `h3_cell_to_lat`, `h3_cell_to_lng` | `h3ToGeo(cell)` → (lat, lon) | non comparé au dernier chiffre | stocker, comme le contour |
| identifiant de cellule `UBIGINT` | `UInt64` | sort en nombre dans le JSON (réglage `output_format_json_quote_64bit_integers = 0`, que le client fixe) | — |
| paramètre `?` | paramètre `{nom:Type}` | **Piège** : une valeur hors du type est repliée sans erreur (300 dans un `UInt8` devient 44) | lier en `Int64` / `Float64`, pas au type de la colonne |
| `duckdb_tables()`, `duckdb_columns()`, `information_schema` | `system.tables`, `system.columns` | — | ces requêtes restent sur DuckDB |

## Schémas ClickHouse

### `dvf_h3` (fait)

```sql
ENGINE = MergeTree
ORDER BY (res, cell)
SETTINGS index_granularity = 1024, min_bytes_for_wide_part = 1073741824
-- plus : INDEX lat_box lat TYPE minmax GRANULARITY 1, INDEX lng_box lng TYPE minmax GRANULARITY 1
```

Le DDL complet est dans `arpent/clickhouse/tables.py`. Chaque choix vient
d'une requête ou d'une mesure :

- **`ORDER BY (res, cell)`** et non `(res, lat, lng)` comme l'index DuckDB.
  Un identifiant H3 range les cellules d'une résolution le long de la
  hiérarchie : des voisines sur la carte sont voisines sur disque, dans les
  deux directions. Les deux index `minmax` écartent alors les granules hors du
  rectangle sur la latitude *et* la longitude, là où un tri `(res, lat, lng)`
  ne coupe que sur la latitude. Mesuré sur les 400 vues : 6 610 lignes lues
  par vue en moyenne, contre 10 896 avec `(res, lat, lng)` et 78 209 sans les
  index. Et la fiche d'une cellule (`res = ? AND cell = ?`, lot 3) devient une
  lecture par clé.
- **Granules de 1 024 lignes** : la table est petite et une vue au niveau de
  la rue ne doit lire que quelques milliers de lignes (8 192 par défaut : 8,2 ms
  par requête au lieu de 6,4).
- **Une seule partie compacte** (`min_bytes_for_wide_part` à 1 Gio, et
  `OPTIMIZE … FINAL` avant l'échange) : une vue lit toutes les colonnes de
  quelques granules, et ouvrir un fichier par colonne coûtait la moitié du
  temps (11,3 ms en partie large, 6,4 ms en partie compacte).
- **Pas de partition** : la table est remplacée entière à chaque chargement,
  jamais complétée, et les six résolutions sont déjà la première colonne de
  la clé.
- **Le contour (`wkt`) est stocké**, calculé par DuckDB à l'export : c'est au
  caractère près ce que rend le chemin DuckDB. Le prix : 173 Mio des 228 Mio
  de la table sur disque. `h3ToGeoBoundary` à la lecture éviterait ce poids,
  n'était pas plus rapide, et demanderait d'accepter des contours égaux à
  une tolérance près plutôt qu'au caractère près : possible, à décider si la
  place compte.
- **`Nullable` partout où DuckDB a des `NULL`** (médianes des maisons d'une
  cellule sans maison, commune inconnue), et le chargeur refuse un `NULL`
  dans une colonne qui n'en prend pas, plutôt que d'écrire 0.

### `dvf` (lot 4, essayé)

Le DDL de l'essai est dans `perf/probe_dvf_box.py`. Ce qu'il en reste à
garder :

- **`ORDER BY (cell7, date_mutation)`**, où `cell7` est la cellule H3 de
  résolution 7 de la vente, colonne `MATERIALIZED` : le site interroge `dvf`
  surtout par rectangle autour d'un point (`market.py`, `nearby_sales`,
  `cell`), et ce tri met les ventes d'un quartier côte à côte. Mêmes index
  `minmax` sur latitude et longitude que `dvf_h3`.
- Les lectures par commune (`code_commune = ?`, lot 5) n'ont alors plus de
  clé : une **projection** triée par `(code_commune, date_mutation)`, ou un
  index `bloom_filter` sur `code_commune`. À mesurer au lot 5 ; une commune
  étant compacte sur la carte, l'index `minmax` sur un code trié par
  département pourrait suffire.
- **Pas de partition par année** : les requêtes couvrent presque toujours
  toutes les années, et la table est remplacée entière.
- `type_local` et `nature_mutation` en `LowCardinality`.
- Taille : à mesurer en production (`SELECT count(*) FROM dvf`). L'essai a
  chargé et fusionné 4 millions de ventes en 9 s.

### `dvf_sections`, `dvf_sections_year`, `cadastre_sections` (lot 5)

Des agrégats par section cadastrale, lus par code de section et par
rectangle. `ORDER BY code` ; `cadastre_sections` porte une géométrie en
texte, à stocker telle quelle comme le contour des cellules. Non essayé.

### Les annonces (lot 6) : voir la section suivante

## Les annonces dans ClickHouse

C'est la partie la plus risquée du plan, et la seule qui change de nature :
`dvf.duckdb` est reconstruit deux fois par an, `listings.db` change toutes les
minutes pendant une indexation.

**Ce qu'on y mettrait** : une copie des colonnes qui servent aux agrégats
(identifiant, site, type de bien, prix, surface, pièces, position, code
INSEE, dates de première et de dernière vue, de retrait…), sans les textes
ni les photos. Les lectures qui veulent le texte ou la dernière
valeur restent sur SQLite.

**Deux façons de la tenir à jour**, dans l'ordre :

1. **Copie entière, échangée d'un bloc** (lot 6). Le worker exporte la table
   et la remplace, exactement comme le chargeur du lot 1 : même code, même
   garantie (l'ancienne ou la nouvelle, jamais un mélange), et les
   modifications comme les suppressions sont traitées sans rien de plus,
   puisque tout est recopié. Fraîcheur : l'intervalle du worker (15 minutes
   par défaut). Coût : proportionnel au nombre d'annonces, à chaque passe. Tant
   qu'un export tient en quelques secondes, c'est la bonne solution ; c'est à
   mesurer sur la vraie base.
2. **Copie incrémentale** (lot 7), seulement si la copie entière devient trop
   lourde : `ReplacingMergeTree` avec une colonne de version, `ORDER BY id`,
   où le worker n'envoie que les annonces vues ou modifiées depuis son dernier
   passage. Une annonce retirée est une ligne dont `removed_at` est rempli
   (c'est déjà ainsi que SQLite la marque) : pas de suppression à propager.
   Trois difficultés connues :
   - `listings` n'a pas de colonne « modifiée le ». `last_seen_at` bouge à
     chaque passage de l'indexeur, mais pas quand un rattrapage complète le
     code INSEE ou les distances (`insee.backfill`, `proximity.backfill`). Il
     faut une colonne de version tenue par déclencheur dans SQLite, ou une
     copie entière chaque nuit pour rattraper ce qui a échappé ;
   - les lectures doivent écarter les anciennes versions (`FINAL`, ou
     `argMax`), ce qui coûte à chaque requête ;
   - une ligne supprimée pour de bon dans SQLite (purge) ne disparaît de
     ClickHouse qu'à la copie entière suivante.

**Les jointures** : `yields.cell_yields` joint les ventes (`dvf_h3`) aux
loyers des annonces. Une fois les deux tables dans ClickHouse, la jointure
s'y fait ; avant, la requête reste entière sur DuckDB. On ne joint jamais à
travers les deux moteurs.

**Avant de lancer le lot 6**, mesurer en production ce que coûtent
aujourd'hui les agrégats d'annonces, pour savoir s'il y a quelque chose à
gagner :

```bash
docker compose -f deploy/compose.yml exec api python -c "
import time
from arpent import duck
for sql in ('SELECT count(*) FROM lbc.listings',
            'SELECT kind, count(*), median(price) FROM lbc.listings GROUP BY kind'):
    t = time.perf_counter(); rows = duck.query(sql); print(round(time.perf_counter() - t, 3), 's', rows[:3])"
```

Si l'agrégat prend des dixièmes de seconde, une copie en colonnes des
annonces vaut la peine, et la première à essayer n'est pas ClickHouse : c'est
une table DuckDB native, recopiée par le worker dans `dvf.duckdb` ou un
fichier voisin. Elle donnerait l'essentiel du gain (ne plus traverser SQLite
ligne à ligne) sans second moteur ni seconde version des requêtes.

## Bascule et retour arrière

Il n'y a pas de bascule d'ensemble : chaque requête portée passe à
ClickHouse le jour où son code est déployé *et* où sa table est chargée, sur
les seules installations qui ont `ARPENT_CLICKHOUSE_URL`.

| Situation | Ce qui se passe |
|---|---|
| Variable absente | DuckDB, comme avant. |
| Variable présente, table pas encore chargée | La requête échoue dans ClickHouse (« Code: 60 »), le site lit DuckDB, réessaie toutes les 30 s. Testé. |
| ClickHouse arrêté ou injoignable | Toutes les requêtes portées lisent DuckDB. Une requête qui tombe sur l'essai de reconnexion y perd au plus 2 s, une fois toutes les 30 s. Testé. |
| ClickHouse lent | Lecture abandonnée à 10 s, puis DuckDB pendant 30 s. |
| Table en cours de rechargement | Les lecteurs voient l'ancienne jusqu'à l'échange, puis la nouvelle, jamais un mélange. Testé avec un lecteur qui interroge pendant le chargement. |
| Chargement raté | La table lue ne change pas ; le chargeur sort en erreur. Testé. |
| Retour arrière | Retirer la variable, relancer `api`, `mcp` et `worker`. Rien à migrer, rien à restaurer : DuckDB n'a jamais cessé d'être à jour. |

Deux limites à connaître :

- **Le repli cache les pannes.** Le site continue de marcher, donc personne
  ne voit que ClickHouse ne sert plus, sinon dans les logs. Le lot 2 ajoute
  un compteur.
- **ClickHouse peut servir une grille plus ancienne que DuckDB**, entre une
  reconstruction de `dvf.duckdb` et le chargement suivant. Aujourd'hui ce
  chargement est manuel ; le lot 2 le confie au worker.

## Les lots

**Lot 0 — Ranger les tables dans DuckDB (hors ClickHouse, à faire d'abord).**
Deux changements dans les scripts de construction, sans rien toucher aux
requêtes :

- `docker/dvf/build_h3.py` : écrire `dvf_h3` dans l'ordre de `(res, cell)`
  (un `ORDER BY` à la fin du `CREATE TABLE … AS`). DuckDB garde les min et
  max de chaque bloc de lignes ; rangée ainsi, une vue de carte ne lit que les
  blocs de sa résolution et de son coin de carte (4 blocs sur 10 dans
  l'essai, pour une vue au niveau de la rue, contre 11 sur 11). Mesuré :
  4 fois moins de CPU par vue, 4 à 6 fois plus de débit. L'index
  `dvf_h3_res_bbox` peut alors être supprimé : `EXPLAIN ANALYZE` montre un
  parcours séquentiel avec ou sans lui.
- `docker/dvf/build_dvf.py` : ranger `dvf` par lieu (par exemple par carré de
  0,1° puis par date) une fois toutes les années chargées. Les années étant
  ajoutées une à une, c'est une réécriture de la table en fin de
  construction, sur la copie `dvf.duckdb.next` qui existe déjà. Les index
  par commune, code postal, année et type restent valables. Mesuré : environ
  3 fois plus de débit sur les ventes autour d'un point.

Ce lot demande une reconstruction des données (`ARPENT_INIT_REFRESH=1`) et se
vérifie en production avec `EXPLAIN ANALYZE` sur une vue de carte (« Row
Groups Scanned »). Il ne dépend de rien dans ce plan et ne prépare pas
ClickHouse : il le rend, pour l'instant, inutile.

Les lots suivants supposent qu'un besoin est apparu (voir « Quand rouvrir la
question »). Chacun est une pull request, livrable seule, sans effet tant que
la variable est absente.

**Lot 2 — Tenir à jour et rendre visible.**
Le worker lance le chargeur après chaque passe d'`arpent-init` (il ne fait
rien quand le contenu n'a pas changé ; il faudra lui éviter l'export
lui-même, en comparant d'abord la date de construction d'`arpent_datasets`).
Un compteur Prometheus par requête portée (lue dans ClickHouse, repliée, en
erreur) et l'état de ClickHouse sur la page d'administration. `deploy/smoke.sh`
vérifie le profil quand il est actif (refus sans mot de passe, comptes, port
fermé). Mutation des lignes du lot 1.

**Lot 3 — Les autres lectures de `dvf_h3`.**
Sept fonctions, aucune table nouvelle : recherche de commune, pile de
cellules, résumé, communes et vue d'ensemble de la carte. Premières rencontres
avec `strip_accents`, `ILIKE`, `any_value`, `list()`.

**Lot 4 — `dvf` et les ventes autour d'un point.**
La table `dvf`, puis `market.py`, `nearby_sales` et `cell`. C'est le lot où
les écarts sont les plus nombreux : quantiles, fenêtres, `FILTER`, arrondis.
L'essai a montré que les deux moteurs peuvent rendre les mêmes médianes ; il
a aussi montré que DuckDB rangé par lieu va deux fois plus vite.

**Lot 5 — Le reste de `dvf` et les sections.**
Les lectures par commune (rendements, historique des prix, zones), les
sections cadastrales, la fiche d'un immeuble, les outils MCP `dvf` et
`dvf_stats`.

**Lot 6 — Les annonces, en copie entière.** Voir plus haut. Précédé de la
mesure en production, et de l'essai d'une table DuckDB native.

**Lot 7 — Les annonces, en copie incrémentale ; les listes.** Seulement si le
lot 6 a montré un gain et que la copie entière ne suffit plus.

## Risques

1. **Un service de plus sans gain mesuré.** À la taille d'aujourd'hui, DuckDB
   bien rangé va plus vite que ClickHouse sur les deux requêtes essayées.
   Continuer au-delà du lot 1 sans nouveau besoin, c'est payer l'exploitation
   d'un second moteur pour un débit moindre.
2. **Deux versions de chaque requête, pour toujours.** DuckDB reste pour la
   démo, les tests et le MCP local. Chaque évolution d'une requête portée se
   fait deux fois, et seul le test d'équivalence dit si elles sont restées
   égales. Il ne tourne que là où il y a un serveur ClickHouse (job
   `integration`) : pas dans les tests ordinaires, pas dans la mutation.
3. **Les écarts silencieux** (arrondi au pair, agrégats vides, `NaN`, ordre
   des égalités, paramètres repliés). Le tableau ci-dessus en liste treize
   marqués « piège » ; chaque requête portée doit avoir, dans son jeu de
   test, les cas qui les déclenchent (cellule sans maison, vue vide, égalités,
   bornes infinies : c'est ce que fait le jeu du lot 1).
4. **Deux copies, deux âges.** ClickHouse en retard sur DuckDB après une
   reconstruction ; et, pour les annonces, en retard sur SQLite de
   l'intervalle du worker.
5. **Le repli qui cache une panne** (lot 2).
6. **La mémoire** : 2 Go de plus sur l'hôte par défaut. ClickHouse 25.8 a
   démarré et chargé la grille sous ce plafond, en occupant 190 à 320 Mo au
   repos.
7. **Ce qui n'a pas pu être vérifié ici** : DuckDB avec la vraie extension
   `h3` ; le service ClickHouse sur un runner GitHub ; `clickhouse-load` dans
   la vraie image du site (essayé dans une image de remplacement, avec le
   code et les dépendances du dépôt).
