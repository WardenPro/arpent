# Le serveur MCP

Le cœur du projet : un serveur MCP (Model Context Protocol) qui permet à un
modèle (Claude Desktop, Claude Code, l'assistant du site ou tout client MCP)
de chercher, analyser et comparer des annonces immobilières et automobiles en
France, et de croiser chaque bien avec les données publiques (DVF, DPE,
Géorisques…).

---

## Fonctionnalités

### Un seul appel pour tout savoir sur un lieu — `dossier`
Une liste d'outils n'est pas une méthode : un modèle à qui on demande « ce
terrain à Fessy, c'est une bonne affaire ? » en appelle deux sur vingt-sept et
répond avec ça, sans jamais apprendre que la carte des argiles, la zone
inondable et la distinction terrain à bâtir / champ étaient à un appel de là —
alors que sur du foncier, **ce sont elles le prix**.

`dossier(place=…, property_type=…)` lance donc tout en parallèle, chaque source
isolée : prix DVF sur la bonne base, six familles de risques Géorisques, DPE de
la commune, rendement locatif, POI, annonces déjà en cache. Une source qui
tombe (Overpass down, commune hors ADEME) dégrade son propre bloc et rien
d'autre — `sources` dit qui a répondu et qui a échoué, `read_this_first` dit ce
que ces chiffres **ne peuvent pas** trancher. **Coût : zéro** sauf
`scrape=True`, qui est la seule branche payante.

Le routage vit dans `playbook.py` et est servi trois fois : dans
`FastMCP(instructions=…)` — le seul texte qu'un client met devant le modèle
*avant* qu'il choisisse un outil —, via l'outil `guide(intent)` et via la
ressource `arpent://guide`. Une fiche par intention (`terrain`, `logement`,
`location`, `voiture`, `zone`) : les outils à enchaîner, l'argument facile à
rater, et les conclusions que la donnée ne permet pas.

### Recherche d'annonces
- **Annonces immobilières en cache.** `search_cache` recherche les mots-clés
  dans le titre et la description complète. Le champ `excerpt` contient
  jusqu'à 6 000 caractères et conserve des passages autour des mots demandés.
  Une mention comme « sans piscine » peut donc expliquer une correspondance.
  Pour vérifier le texte original, appeler `listing_facts(listing_id)`, puis
  demander les parties suivantes avec `part=2` et ainsi de suite jusqu'à
  `parts`. Les loyers et les charges sont extraits du texte entier dès le
  premier appel.
- **Leboncoin** via Web Unlocker, puis proxy résidentiel, puis navigateur : chaque palier n'est tenté qu'après un échec du précédent (erreur, délai, page de blocage, page vide)
- **SeLoger** via proxy résidentiel, puis navigateur stealth (anti-bot)
- Indexation automatique en base SQLite à chaque recherche
- Filtres : prix, surface, localisation, type de bien, carburant, kilométrage…
- **Une zone n'est payée qu'une fois par fenêtre de fraîcheur** (`freshness.py`) :
  chaque recherche en direct note la zone lue (ville, code postal, département
  ou cercle), ses filtres et son texte (table `area_sweeps`). Une recherche
  suivante sur la même zone, ou une zone qu'elle contient (le département
  contient ses codes postaux, un cercle les cercles intérieurs), avec des
  filtres au moins aussi étroits, est servie depuis la base tant que ce
  balayage a moins de `ARPENT_SEARCH_MAX_AGE_DAYS` jours (5) : `source: "cache"`,
  âge et zone dans `freshness`. Un balayage partiel (arrêté à `limit`) ne
  sert que les pages qu'il peut remplir. Les balayages de département de
  l'indexeur comptent aussi.
- **Deux recherches simultanées sur une zone n'en font qu'une** : un bail par
  zone (table `search_leases`, partagé entre processus par le fichier SQLite)
  fait attendre la seconde, qui relit ensuite la base. `refresh=true` force
  une recherche en direct, seulement sur demande explicite de l'utilisateur ;
  deux `refresh` simultanés ne paient toujours qu'une fois.

### Analyse immobilière — 3 sources de prix
- **DVF local** (DuckDB) — données notariales Etalab, fenêtre glissante de ~5 ans
  (~3,5M transactions/an ; Etalab retire l'année la plus ancienne chaque année)
- **OpenDataSoft DVF** — même source, sans clé API, stats temps réel (médiane/P25/P75)
- **Cohort DB** — comparaison avec les biens similaires déjà indexés localement
- **Prix de marché local** — médiane des k ventes DVF les plus proches
  (~200-700 m en ville), et non la médiane communale : à Nancy celle-ci masque
  un écart de 1 à 2 entre Haussonville (1614 €/m²) et Stanislas (3371 €/m²)
- **Score de décote robuste** — z-score MAD + comparabilité + pénalités
- **Trois bases de prix, pas une** — un logement se compare au m² habitable, un
  **terrain** au m² de *terrain* (et de préférence aux « ventes de terrain à
  bâtir » de DVF, un champ se négociant 40 fois moins cher qu'une parcelle
  viabilisée), un **parking/garage** au prix entier : le €/m² d'un box de 12 m²
  n'est pas un prix que quelqu'un traite. Avant, terrains et parkings tombaient
  sur la cohorte des logements, ne trouvaient aucun comparable et sortaient
  `null` — 8 % du cache, et la majorité des annonces en zone rurale.
- **Rendement locatif brut** — loyer médian €/m² × 12 / prix de vente médian
  €/m², par maille et par commune (`rental_yield`). Nos annonces de location
  d'un côté, DVF de l'autre : aucune donnée externe. Brut et jamais net, avec
  les réserves explicites (loyers demandés vs prix signés, charges parfois
  comprises, mix de surfaces corrigé en comparant au même type de logement).
  Le chiffre principal porte sur toutes les locations ; `by_furnishing` donne
  les meublées et les non meublées à part (`n`, `rent_ppsqm`, `rent_median`,
  `yield_pct`, nuls sous 3 annonces), et `furnished=true|false` n'en garde
  qu'un côté. Une annonce qui ne dit pas son état n'est comptée dans aucun.
- **Loyer de référence par commune** (`rent_estimate`) — la « Carte des loyers »
  de l'ANIL et du ministère du Logement : loyer d'annonce prédit en €/m²,
  charges comprises, location vide, pour toutes les communes de France
  (appartements, T1-T2, T3+, maisons), avec son intervalle à 95 %. C'est le
  loyer d'un cash-flow quand l'annonce n'en donne pas, et celui de
  `rental_yield` là où le cache a moins de 3 locations (`rent_source`).
  Plusieurs logements d'une même commune se chiffrent en un seul appel
  (`items=[{id, surface, rooms, property_type, furnished}, …]`, 50 au plus) :
  la commune et les réserves communes sont dites une fois. Avec
  `furnished=true`, le loyer vide est augmenté de la prime du meublé
  (`premium` : `pct`, `origin`, `source`, `note`), mesurée sur les annonces de
  la commune à type et surface comparables (10 de chaque côté au moins), sinon
  la moyenne nationale : +10 % à surface et nombre de pièces comparables,
  [étude ANIL 2026](https://www.anil.org/actualites-evenements/details/location-meublee-des-loyers-en-moyenne-10-plus-eleves-que-dans-la-location-nue/)
  (chiffre repris d'extraits de recherche, page à relire).
  L'intervalle à 95 % ne vaut que pour le vide : il est nul en meublé.
- **Meublé ou non** (`furnished` : `true`, `false`, ou `null` quand l'annonce ne
  le dit pas) — lu dans l'attribut du site, sinon dans le titre et la
  description ; un texte ambigu (« meublé ou non », « possibilité meublé »)
  donne `null`. Filtre de `search`, `search_cache`, `dossier` et
  `rental_yield` ; dans `rental_cashflow`, l'état auquel correspond le loyer
  saisi, pour comparer les régimes nu et LMNP chacun avec son loyer.

### Données complémentaires
- **DPE** (ADEME) — étiquette énergie / GES par adresse
- **Géorisques** — inondation, sismicité, ICPE, radon, sols pollués…
- **Tarifs électricité** (CRE) — historique Tarif Bleu base/HPHC/Tempo
- **Géocodage** — INSEE, code postal, coordonnées GPS

### Automobiles
- Détection de sous-évaluation voitures (`detect_underpriced_cars`)
- **Modèle de prix hédonique** — `log(prix) ~ année + km + carburant + boîte`,
  ajusté par (marque, modèle) sur la cohorte elle-même. Il donne un **prix
  attendu pour cette voiture-là**, une **fourchette** et un écart en σ, là où
  la médiane des 20 plus proches donnait le prix du milieu d'un nuage : à
  210 000 km, les 20 plus proches en ont presque tous bien moins, donc leur
  médiane est un prix auquel aucune telle voiture ne se vend et la « décote »
  qu'elle affiche est en réalité le kilométrage. Refusé plutôt que bricolé
  quand la cohorte est trop mince, que le coefficient kilométrique sort positif
  ou que σ est trop large — la médiane des k plus proches reste le repli, et
  `reference_model` dit lequel a servi.
- **Ancrage sur la cote externe** (`enrich=True`, lacentrale puis argus) — la
  seule chose ici qui voie le **niveau** : tout le reste est ajusté sur des prix
  *demandés* d'une seule place de marché, donc si tous les vendeurs d'un modèle
  dans une région demandent 15 % de trop, la référence apprend ce niveau gonflé
  et trouve la cohorte normale. L'écart (`anchor.bias_pct`) baisse la
  **confiance**, jamais le prix attendu : un chiffre scrapé, pour une voiture
  dont on ignore options et état, n'a pas à déplacer un prix — mais il a le
  droit de dire à quel point croire une décote mesurée contre une cohorte avec
  laquelle il n'est pas d'accord. Facteur borné (jamais sous ×0,5), inactif sous
  5 % d'écart.
- Filtres : marque, modèle, année, kilométrage, carburant, état

Une recherche voiture passe par `search` avec **`kind="car"`** — c'est ce qui
sélectionne la catégorie Voitures (2) de leboncoin. Sans lui la requête part
sur l'immobilier et ne renvoie rien d'exploitable.

```jsonc
// Toyota Auris à moins de 11 000 €
{ "site": "leboncoin",
  "filters": { "kind": "car", "brand": "Toyota", "model": "Auris",
               "price_max": 11000 } }
```

| Filtre | Valeurs |
|---|---|
| `brand` / `model` | texte libre, accents optionnels (`Citroen` = `Citroën`) |
| `price_min` / `price_max` | € |
| `year_min` / `year_max` | année-modèle |
| `mileage_min` / `mileage_max` | km |
| `fuel` | `essence`, `diesel`, `electrique`, `hybride`, `gpl` |
| `gearbox` | `manuelle`, `automatique` |
| `vehicle_type` | `berline`, `suv`, `citadine`, `break`, `monospace`, `coupe`, `cabriolet`, `4x4`, `utilitaire` |
| `city` / `zipcode` / `department` / `near` | localisation (une seule) |
| `seller_kind` | `private`, `pro` |

Les libellés sont comparés en forme *foldée* (minuscules, accents retirés) des
deux côtés — côté matcher Python comme côté SQL des cohortes — parce que
leboncoin écrit « Citroën » et « Électrique » là où l'appelant tape « Citroen »
et « electrique ».

---

## Architecture

Le [guide d'architecture](ARCHITECTURE.md) décrit les flux de données,
les frontières entre processus et le chemin conseillé vers des conteneurs.

```
arpent/
├── arpent/
│   ├── server.py          # Outils MCP (FastMCP) — point d'entrée principal
│   ├── playbook.py        # Routage pour l'IA: instructions serveur + fiches
│   ├── dossier.py         # Fan-out parallèle: tout sur un lieu en un appel
│   ├── opendata.py        # DVF, DPE, Géorisques, électricité, stats marché ODS
│   ├── browser.py         # Pool patchright (stealth Chromium partagé)
│   ├── brd.py             # BrightData Web Unlocker (API /request)
│   ├── proxy_client.py    # BrightData proxy rotatif (datacenter/residential)
│   ├── scoring.py         # Modèle de classement (pénalités, z-MAD, confiance)
│   ├── market.py          # Prix local: k ventes DVF les plus proches (1 requête)
│   ├── duck.py            # Connexion DuckDB partagée (DVF + listings ATTACHés)
│   ├── yields.py          # Rendement locatif brut (loyers du cache × ventes DVF)
│   ├── hedonic.py         # Modèle de prix auto (OLS log-prix) + ancrage cote
│   ├── settings.py        # Config typée, validée et résumée au démarrage
│   ├── budget.py          # Dépense BrightData persistée + plafond journalier
│   ├── backends.py        # Noms canoniques des backends + alias
│   ├── store.py           # SQLite — annonces + cache de réponses persistant
│   ├── filters.py         # Schéma de filtres neutre + filtrage post-fetch
│   ├── aggregate.py       # Stats (médiane, quartiles, écart à la médiane)
│   ├── geo.py             # Géocodage (Nominatim) et POIs (Overpass)
│   ├── cache.py           # TTL cache 2 niveaux (mémoire + SQLite) + single-flight
│   ├── schemas.py         # Modèles Pydantic : Listing, SearchResult, Money…
│   ├── url_safety.py      # Validation des URL avant accès réseau
│   ├── adapters/
│   │   ├── base.py        # ABC ScrapeAdapter + registre
│   │   ├── leboncoin.py   # Leboncoin (JSON /finder/search + SSR __NEXT_DATA__)
│   │   ├── seloger.py     # SeLoger (SSR /classified-search + UFRN détail)
│   │   └── lacentrale.py  # Référence de prix auto (enrich=True), hors registre
│   ├── indexer/           # Parcours des annonces et checkpoints
│   └── web/               # API de lecture, cohortes de la carte et assets
├── docker/dvf/            # Builder DuckDB DVF depuis archives Etalab
├── scripts/               # Bulk scrape, refresh cron, smoke, check stealth
├── tests/                 # Tests pytest (offline, sans réseau ni navigateur)
├── ops/                   # datasette (browse.sh), timer systemd de refresh
├── .github/workflows/     # CI, nightly, release, déploiement
├── run_mcp.sh             # Lanceur MCP avec env BrightData
├── docs/                  # Rapport d'audit et guide contributeur
├── pyproject.toml         # Deps, config pytest et ruff (source de vérité)
└── requirements.txt
```

### Flux — Détection de sous-évaluation immobilière

```
search() ──► annonces indexées en SQLite
                │
                ▼
detect_underpriced(city)
    ├── market.py     ──► médiane des k ventes DVF les plus proches
    │                     (1 requête DuckDB pour tout le lot, ~0,1 s)
    ├── DVF commune   ──► repli quand trop peu de ventes proches
    └── Cohort DB     ──► repli quand DVF ne couvre pas la commune
                │
                ▼
    scoring.py : z-MAD × comparabilité × pénalités ──► score
```

### Le score, en une phrase par facteur

| Facteur | Rôle |
|---------|------|
| `robust_z` | Écart au marché **local**, en déviations MAD. Le seuil s'adapte à la dispersion du quartier au lieu d'un % fixe. |
| `comparability` | Le bien ressemble-t-il à son cohorte (surface, distance ; année et km pour l'auto). Moyenne géométrique : une dimension aberrante plombe le tout. |
| `confidence` | Taille du cohorte × dispersion × comparabilité. Un gros cohorte ne suffit plus à afficher `high`. |
| `penalties` | Dévalorisation graduée, **jamais d'exclusion**. Un viager est écrasé (×0,03), « travaux à prévoir » à peine touché (×0,9) : c'est une décote réellement exploitable. Une mention niée (« jamais accidentée », « viager : non ») ne compte pas. Chaque pénalité renvoie le texte qui l'a déclenchée. |

Résultats triés par `score`, pas par `decote_pct` : la plus forte décote brute
est presque toujours un viager, une épave ou un lot mal étiqueté.

---

## Outils MCP exposés

| Outil | Description |
|-------|-------------|
| `dossier` | **Tout sur un lieu en un appel** : prix DVF, risques, DPE, rendement, POI, cache — en parallèle, gratuit sauf `scrape=True` |
| `parcel` | Parcelle cadastrale + zonage PLU / carte communale / RNU + contrôle de surface, à partir d'un **point exact** (jamais celui d'une annonce, flouté) ; gratuit |
| `guide` | Marche à suivre par intention (`terrain`, `logement`, `location`, `voiture`, `zone`) |
| `search_cache` | **Recherche gratuite dans les annonces déjà indexées** : filtres, mots-clés (« vue mer »), cercle, tri par décote — à appeler avant `search` |
| `listing_facts` | Description originale d'une annonce en cache, par parties de 6 000 caractères, et données locatives avec les passages sources |
| `search` | Recherche d'annonces en direct (immo ou auto, payant) avec indexation auto en DB |
| `get_listing` | Détail d'une annonce par URL |
| `detect_underpriced` | Analyse prix immobilier vs marché (3 sources ; logements, terrains, parkings) |
| `rental_yield` | Rendement locatif brut d'une commune + par maille (loyers du cache × DVF ; Carte des loyers faute de locations en cache) |
| `rent_estimate` | Loyer de référence d'une commune et loyer mensuel pour une surface, ou pour plusieurs logements en un appel (`items`) (Carte des loyers, toutes communes, gratuit) |
| `property_tax_estimate` | Taxe foncière estimée d'un logement ou d'un immeuble : taux votés de la commune × valeur locative moyenne d'un logement ramenée au m², avec sa fourchette (REI de la DGFiP, toutes communes, gratuit) |
| `detect_underpriced_cars` | Analyse prix automobile : modèle de prix ajusté + cote externe |
| `dvf` | Transactions notariales DVF par commune/code postal |
| `dvf_stats` | Statistiques agrégées DVF |
| `dvf_db_info` | Infos sur la base DuckDB locale : lignes par année, et la date de chaque jeu de référence (`datasets` : ventes, grille, sections, gares et écoles, commerces santé et arrêts, loyers) |
| `opendata_market` | Stats marché OpenDataSoft (médiane €/m² par commune, sans clé API) |
| `dpe` | DPE par commune ou adresse |
| `georisques` | Risques naturels/technologiques par code INSEE |
| `list_georisques_kinds` | Types de risques disponibles |
| `geocode` | Adresse → INSEE + coordonnées GPS |
| `insee_lookup` | Code postal → codes INSEE |
| `electricity_tariff` | Historique tarifs réglementés EDF (CRE) |
| `pois` | Points d'intérêt autour d'un bien |
| `list_poi_categories` | Catégories de POI acceptées par `pois` |
| `listings_stats` | Stats sur les annonces indexées en DB |
| `listings_gap` | Gaps de prix dans la base locale |
| `cache_stats` | Stats du cache d'annonces + du cache de réponses (mémoire et disque) |
| `scrape_backends` | Backends disponibles + dépense BrightData (jour + session) |
| `proxy_fetch` | Fetch HTTP via proxy BrightData, limité aux hôtes autorisés |
| `proxy_probe` | Test connectivité proxy |
| `list_sites` | Sites supportés |
| `shutdown_browser` | Fermer le pool de navigateurs |

---

## Installation

### Prérequis

- Python 3.11+
- Compte [BrightData](https://brightdata.com) avec zones `residential` et `unlocker` (pour contourner l'anti-bot)

### Setup

```bash
git clone https://github.com/WardenPro/arpent.git
cd arpent
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/patchright install chromium
```

### Variables d'environnement

À placer dans un fichier `.env` à la racine (chargé automatiquement au
démarrage du serveur) ou exporter dans l'environnement.
Un modèle sans identifiants se trouve dans [`.env.example`](../.env.example).
Les identifiants BrightData (jeton, zones, mots de passe, ID client, plafond)
peuvent aussi être saisis sur la page d'administration du site : ils sont
chiffrés avec `ARPENT_SECRET_KEY` et relus par le serveur sans redémarrage. Une
valeur définie ici reste prioritaire (voir [SITE.md](SITE.md#brightdata-depuis-le-site)).

```bash
# BrightData Web Unlocker — backend "unlocker"
BRD_TOKEN=xxxxxxxx
BRD_ZONE=lbcscraper

# BrightData proxy rotatif — backend "proxy" (residential) et outils
# proxy_probe / proxy_fetch. Le customer id est partagé entre les zones ;
# chaque zone a son propre nom + mot de passe.
BRD_CUSTOMER=hl_xxxxxxxx
BRD_PROXY_HOST=brd.superproxy.io   # défaut
BRD_PROXY_PORT=44445               # défaut (cert CA 44445)
BRD_PROXY_COUNTRY=fr               # défaut

BRD_RESIDENTIAL_ZONE=xxxxx
BRD_RESIDENTIAL_PASSWORD=xxxxx
BRD_DATACENTER_ZONE=xxxxx
BRD_DATACENTER_PASSWORD=xxxxx
# Certificat de l'autorité du proxy si celui-ci intercepte HTTPS.
# BRD_PROXY_CA_BUNDLE=/chemin/vers/brightdata-ca.pem
# Dérogation explicite, déconseillée en production :
# BRD_PROXY_INSECURE=1
# Hôtes publics supplémentaires autorisés pour proxy_fetch, séparés par virgule.
# ARPENT_PROXY_FETCH_ALLOWED_HOSTS=api.example.com

# Navigateur local — backend "browser"
DISPLAY=:99
HEADLESS=false

# DVF local DuckDB — optionnel, fallback sur OpenDataSoft si absent
DVF_DB_PATH=~/arpent/.cache/dvf/dvf.duckdb

# Cache annonces SQLite (défaut : ~/.arpent/listings.db)
ARPENT_CACHE_DB=~/.arpent/listings.db

# Optionnel — miroir local des extensions DuckDB (`h3`, `sqlite`). La carte et
# le builder H3 tentent `LOAD` d'abord, puis ce dépôt, puis le dépôt amont.
# Utile sur une machine sans accès à extensions.duckdb.org : disposition
# attendue `<repo>/v<version>/<plateforme>/<nom>.duckdb_extension`.
ARPENT_DUCKDB_EXTENSION_REPO=/opt/duckdb-extensions

# Optionnel — épingler l'id du dataset DPE ADEME. Par défaut il est
# auto-redécouvert par titre si ADEME le déplace (ce qui est déjà arrivé).
DPE_DATASET_ID=meg-83tjwtg8dyz4vv7h1dqe

# Optionnel — instance Overpass préférée. Deux miroirs sont essayés
# automatiquement en cas de 504/429.
OVERPASS_URL=https://overpass-api.de/api/interpreter

# Optionnel — serveur API Carto de l'IGN (cadastre et urbanisme, outil `parcel`).
ARPENT_APICARTO_BASE=https://apicarto.ign.fr/api

# Cache de réponses, 2 niveaux.
#   mémoire : rapide, meurt avec le process
#   disque  : table `kv_cache` dans ARPENT_CACHE_DB, survit aux redémarrages du
#             serveur MCP — c'est ce qui évite de repayer BrightData pour une
#             recherche déjà faite. Mettre CACHE_DISK_TTL_SECONDS=0 le désactive.
CACHE_TTL_SECONDS=600
CACHE_DISK_TTL_SECONDS=3600

# Fraîcheur d'une zone : `search` sert depuis la base une zone déjà lue il y a
# moins de N jours (filtres au moins aussi étroits), sans requête payante.
# 0 = toujours en direct. Par appel : `max_age_days`, ou `refresh=true`.
ARPENT_SEARCH_MAX_AGE_DAYS=5
# Attente maximale d'une recherche sur une zone qu'une autre recherche est en
# train de lire (s), avant de chercher quand même.
ARPENT_SEARCH_WAIT_SECONDS=150

# Coupe-circuit de dépense BrightData, plafond par JOUR (UTC). Une fois
# l'estimation atteinte, les backends payants refusent de partir et lèvent
# BudgetExceeded ; `backend="browser"` continue gratuitement.
# La consommation est cumulée dans SQLite (table `spend`) : elle survit aux
# redémarrages du serveur MCP, sans quoi le plafond ne voudrait rien dire —
# le serveur redémarre à chaque session client.
# Vide ou 0 = pas de plafond. BRD_MAX_USD_PER_SESSION reste accepté (alias).
BRD_MAX_USD_PER_DAY=5.00

# Optionnel — tarifs utilisés pour l'estimation (défauts : liste publique BD)
BRD_UNLOCKER_USD_PER_REQ=0.0015
BRD_PROXY_USD_PER_GB=8.40
```

Sans BrightData, seul le backend `browser` (patchright local) fonctionne ;
les outils open data (DVF, DPE, Géorisques, géocodage) n'ont besoin
d'aucune clé.

### Construire la base DVF locale (optionnel mais recommandé)

Une commande construit tout ce qui manque (ventes, grille, sections, gares et
écoles, loyers) et refait ce qui est trop vieux ; relancée, elle ne fait rien
tant que tout est à jour, et `--status` date chaque jeu
([EXPLOITATION.md](EXPLOITATION.md#données-de-référence--arpent-init)) :

```bash
.venv/bin/arpent-init             # la première fois : plusieurs Go, ~1 h
.venv/bin/arpent-init --status
```

Le worker la lance tout seul, au démarrage puis chaque jour, et `serve.sh site`
à chaque lancement. Chaque script se lance aussi seul, pour un jeu précis :

```bash
cd docker/dvf
docker compose run --rm dvf-builder
```

Ou directement, sans Docker :

```bash
DVF_DB_PATH=~/arpent/.cache/dvf/dvf.duckdb .venv/bin/python docker/dvf/build_dvf.py
```

Par défaut (`DVF_YEARS=auto`) le builder lit la liste des fichiers du jeu
data.gouv.fr « Demandes de valeurs foncières géolocalisées » et ingère **toutes
les années publiées** — DVF est une fenêtre glissante d'environ 5 ans, Etalab
retire l'année la plus ancienne chaque année. L'année en cours arrive d'abord
pour son premier semestre (`full-2026-s1.csv.gz`), puis entière à la livraison
suivante : relancer le build la remplace. L'ancienne arborescence
`files.data.gouv.fr/geo-dvf/latest/csv/` est une archive arrêtée à 2025 ; le
builder ne la lit plus. Compter ~3,5M lignes et ~250 Mo
de base par année (~1,5 Go pour la fenêtre complète), plus ~100 Mo de
téléchargement temporaire par année.

En fin de build, le script imprime le contenu réel de la base année par année
et sort en code 1 si une année demandée manque — un téléchargement raté ne
passe plus inaperçu.

Le build enchaîne ensuite sur `build_h3.py`, qui agrège les ventes sur une
**grille H3** (résolutions 5 à 10) dans la table `dvf_h3` — c'est ce que lit la
carte. `DVF_SKIP_H3=1` le désactive ; pour ne régénérer que la grille :

```bash
.venv/bin/python docker/dvf/build_h3.py .cache/dvf/dvf.duckdb
```

Compter ~30 s et ~100 Mo pour 7,2M ventes. Pourquoi H3 plutôt que les sections
cadastrales : une section varie de trois ordres de grandeur en surface, donc sa
médiane n'est pas comparable à celle de sa voisine. Les cellules H3 sont
équi-aires à résolution donnée et s'emboîtent 1:7, donc changer d'échelle au
zoom garde le même sens. Res 8 (531 m d'arête) ≈ la maille de 500 m que le
détecteur utilise déjà.

Il termine par `build_pois.py` : gares SNCF et écoles (tables `ref_stations`,
`ref_schools`), d'où viennent les distances des annonces et les filtres
`station_max_m` / `school_max_m` de `search_cache`. `DVF_SKIP_POIS=1` le
désactive ; pour ne régénérer que ce référentiel, puis rattraper le cache :

```bash
.venv/bin/python docker/dvf/build_pois.py .cache/dvf/dvf.duckdb
.venv/bin/python -m arpent.proximity --refresh
```

Puis par `build_places.py` : commerces et santé (BPE de l'Insee) et arrêts
de bus, tram et métro (OpenStreetMap, une requête par région), en table
`ref_places`, que lisent les « Environs » d'une annonce (docs/EXPLOITATION.md).
`DVF_SKIP_PLACES=1` le désactive.

Puis par `build_rents.py` : la « Carte des loyers » (data.gouv.fr, quatre
fichiers de ~35 000 communes, édition la plus récente trouvée par l'API), en
table `ref_rents`, que lisent `rent_estimate`, `rental_yield` et la carte du
site en Location.
`DVF_SKIP_RENTS=1` le désactive, `RENTS_DATASET=<slug>` fige une édition, et un
fichier vide ou tronqué laisse les lignes précédentes en place :

```bash
.venv/bin/python docker/dvf/build_rents.py .cache/dvf/dvf.duckdb
.venv/bin/python docker/dvf/build_rents.py .cache/dvf/dvf.duckdb \
    --file apartment=pred-app-mef-dhup.csv --year 2025   # un fichier déjà téléchargé
```

Sans cette base, `dvf` et `detect_underpriced` utilisent automatiquement l'API
OpenDataSoft.

> **Couverture DVF** : l'Alsace-Moselle (départements 57, 67, 68) relève du
> livre foncier et non du cadastre — ces communes sont absentes de DVF, côté
> DuckDB comme côté OpenDataSoft. `opendata_market` renvoie une erreur
> explicite ; `detect_underpriced` bascule sur la cohorte du cache local.

---

## Configuration MCP

### Claude Code

Créer ou compléter `.mcp.json` à la racine du projet :

```json
{
  "mcpServers": {
    "arpent": {
      "type": "stdio",
      "command": "/chemin/vers/arpent/.venv/bin/python",
      "args": ["-m", "arpent.server"],
      "env": {
        "DISPLAY": ":99"
      }
    }
  }
}
```

Les identifiants BrightData sont lus depuis le `.env` du projet — pas
besoin de les dupliquer ici.

### Claude Desktop

Même config dans :
- macOS : `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows : `%APPDATA%\Claude\claude_desktop_config.json`

### Lancement direct

```bash
./run_mcp.sh
# ou
.venv/bin/python -m arpent.server
```

---

## Sources de données (toutes gratuites, sans clé API)

| Source | Données |
|--------|---------|
| [Etalab DVF](https://www.data.gouv.fr/fr/datasets/demandes-de-valeurs-foncieres/) | Transactions notariales |
| [OpenDataSoft DVF](https://public.opendatasoft.com/) | DVF géolocalisé, stats marché |
| [ADEME DPE](https://data.ademe.fr/) | Diagnostics de performance énergétique |
| [Géorisques](https://georisques.gouv.fr/api) | Risques naturels et technologiques |
| [CRE](https://www.cre.fr/) | Historique tarifs électricité |
| [geo.api.gouv.fr](https://geo.api.gouv.fr/) | Géocodage communes françaises |

---

## Ajouter un nouvel adaptateur de site

```python
# arpent/adapters/monsite.py
from .base import ScrapeAdapter, registry

class MonSiteAdapter(ScrapeAdapter):
    id = "monsite"
    domains = ("monsite.fr",)

    async def search(self, query=None, filters=None, page=1, limit=20):
        ...  # retourne list[Listing]

    async def get_detail(self, url):
        ...  # retourne Listing

registry.register(MonSiteAdapter())
```

Importer dans `adapters/__init__.py` — détecté automatiquement par les outils MCP.

---

## Tests

Suite entièrement offline (aucun réseau, aucun navigateur) :

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
.venv/bin/ruff check .
```

Les tests écrivent dans une base temporaire (`tests/conftest.py` force
`ARPENT_CACHE_DB`) — le cache local n'est jamais touché.

Une nuance : les tests de la carte construisent une vraie base DuckDB, donc ils
ont besoin des extensions `h3` (community) et `sqlite`, téléchargées au premier
usage. Derrière une politique de sortie réseau qui bloque
`community-extensions.duckdb.org`, `tests/h3_shim.py` prend le relais — mêmes
fonctions SQL, servies par le paquet Python `h3` et par le binaire du wheel
`duckdb-extension-sqlite-scanner`. Pour rejouer la suite carte hors ligne :

```bash
.venv/bin/pip install h3 duckdb-extension-sqlite-scanner
```

Là où les extensions se téléchargent (CI comprise), le shim ne s'active pas.

Le lint est volontairement réglé en détecteur de bugs (pyflakes, bugbear,
imports) et non en formateur : `ruff format` n'est pas imposé.

La CI (`.github/workflows/ci.yml`) rejoue lint, typage et tests sur Python 3.11, 3.12 et 3.13 ; la grille complète des tests est dans [TESTING.md](TESTING.md).

Vérifications manuelles (réseau requis) :

```bash
./ops/browse.sh                              # UI datasette sur le cache
.venv/bin/python scripts/smoke.py            # 1 recherche + 1 détail LBC
.venv/bin/python scripts/demo_metz.py        # chaîne geocode → pois → search
.venv/bin/python scripts/check_stealth.py    # empreinte du navigateur
```

---

## Notes

- Le profil browser est persistant (`~/.cache/arpent/profile`) — les cookies survivent aux redémarrages
- Les parsers sont défensifs : champ manquant → `None`, jamais une exception
- DataDome/Cloudflare peuvent nécessiter un solve manuel en mode headed lors de la première utilisation
