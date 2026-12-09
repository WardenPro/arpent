# PLAN — Carte + vue d'analyse

> **Document historique, conservé pour ses décisions de conception.** Écrit le
> 2026-07-27 comme handoff avant une coupure de contexte, il décrivait alors un
> travail à faire ; les phases 0 à 2 ont depuis été réalisées et livrées
> (`mcp_scraper/web/`, `ops/map.sh`, `ops/atlas.sh`, `docker/dvf/build_h3.py`).
> Ce qui reste utile : le §2 (les captures de référence et ce qu'on en a
> retenu), le §3 (les décisions arrêtées, à ne pas re-débattre) et la phase 3,
> qui n'est pas faite.
>
> Pour l'état courant du projet, se référer au [README](README.md) et à
> [TODO.md](TODO.md) — pas à ce fichier. Son ancien paragraphe « état git »
> annonçait `build_h3.py` comme jamais exécuté, ce qui n'est plus vrai.

---

## 1. Objectif

Un indexeur d'annonces immobilières croisé avec l'open data, avec deux
surfaces d'affichage, sur le modèle de captures d'écran d'un outil comparable
(4 captures de référence) :

1. **Une carte** (captures 2 à 4) — mailles colorées par prix, bâtiments
3D, panneau de couches, dossier détaillé au clic.
2. **Une vue d'analyse** (capture 1) — nuage de points de l'espace latent des
annonces, table paginée, recherche, copilote LLM.

---

## 2. Ce que les captures ont appris

**L'indice technique principal est H3** (la grille hexagonale d'Uber,
<https://www.uber.com/us/en/blog/h3/>) pour agréger les ventes sur la carte.

### Identification des captures


| Capture             | Ce que c'est                                                                                                                                                                                                                                                                                                                                                                                                            |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1 — nuage de points | **Embedding Atlas** (Apple, open source, `pip install embedding-atlas`, v0.22.0 dispo sur PyPI). Signatures : labels de clusters auto-générés par mots-clés (« Maison-Propriété-familiale-Villa »), sélecteur « Full Text », types de colonnes affichés (`title (VARCHAR)`, `sous_cotation (DOUBLE)`), table paginée en bas, DuckDB-WASM + Mosaic dessous. Le panneau « Copilote marché » à droite est un ajout propre à l'outil. |
| 2, 3, 4 — cartes    | Attribution « © Mapbox © OpenStreetMap » → **Mapbox GL JS**. Bâtiments 3D en extrusion, ID bâtiment `BW2318FNGQ3A` = format **RNB** (Référentiel National des Bâtiments) → probablement jointe à la **BDNB** (CSTB), qui pré-joint DPE + DVF + parcelle + risques au bâtiment.                                                                                                                                          |


### Inventaire des couches vues dans les captures

- **MAILLES · VENTES DVF** — colorer par : Nombre de ventes / Médiane €/m².
6 classes + « donnée absente ». (Dans les captures = sections cadastrales ;
**ici ce sera H3**, cf. §3.)
- **BÂTIMENTS** — colorer par : Aucun, Prix médian section, Prix médian
commune, Classe énergie (DPE), Classe GES, Conso énergie (kWh/m²/an),
Période de construction, Énergie de chauffage, Nombre de logements, Nombre
de niveaux, Surface parcelle, Année de construction, Statut du bâtiment,
DPE disponible, Annonce en cours, Nombre d'annonces, Risque inondation
(aléa), Retrait-gonflement argiles, Radon (commune), Sismicité (commune),
Zonage PLU.
- **SUPERPOSITIONS** — Zones de risques (Géorisques), Zonage PLU (contours,
U rouge / AU orange…).
- Bascules fond de carte : **Satellite** / **Nuit**.
- Barre du bas : **Cockpit | Couches | Zones**. Pied : `z 15.2 · 14+ = bâtiments 3D · clic = détail`.
- **Dossier au clic sur un bâtiment** : id RNB, adresse, commune, médiane
section, médiane commune, statut, nb logements, nb niveaux, parcelle(s),
surface parcelle / Risques Géorisques (argiles, radon, sismicité) /
Urbanisme PLU + lien règlement / Permis sur la parcelle (Sitadel) / liste
des ventes DVF du bâtiment (date, prix, €/m²) / annonces en cours au niveau
bâtiment avec un **score de rattachement** (`building· 97%`).
- Infobulle maille : `54395 / 2 407 €/m² / 1143 ventes`.

---

## 3. Décisions déjà arrêtées (ne pas re-débattre)


| Sujet                       | Décision                                                                                                                                      | Raison                                                                                                                                                                                                                                                                                                              |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Agrégation spatiale         | **H3**, résolutions 5→10                                                                                                                      | Recommandé pour ce besoin. Les sections cadastrales varient de 3 ordres de grandeur en surface → médianes non comparables entre voisines. H3 est équi-aire et s'emboîte 1:7, donc changer de résolution au zoom garde le même sens. Res 8 = 531 m d'arête ≈ la grille 500 m déjà utilisée par le détecteur. |
| Extension H3                | `**INSTALL h3 FROM community` dans DuckDB** — *vérifié, fonctionne*                                                                           | Zéro dépendance Python. Fonctions confirmées présentes : `h3_latlng_to_cell`, `h3_cell_to_lat/lng`, `h3_cell_to_boundary_wkt`, `h3_get_hexagon_edge_length_avg`, `h3_cell_to_parent`.                                                                                                                               |
| Bibliothèque carte          | **MapLibre GL JS**, pas Mapbox                                                                                                                | API identique, pas de token, pas de facture (l'utilisateur est contraint budgétairement — cf. BrightData). Basculable sur Mapbox en changeant l'URL du style si un jour il veut le satellite Mapbox.                                                                                                                |
| Serveur web                 | **Starlette + uvicorn**                                                                                                                       | *Déjà installés* (viennent avec `mcp`). Pas de FastAPI à ajouter.                                                                                                                                                                                                                                                   |
| Base                        | **Une seule connexion DuckDB** qui `ATTACH` le SQLite des annonces (`INSTALL sqlite; ATTACH '~/.lbc-cache/listings.db' AS lbc (TYPE sqlite)`) | Permet de joindre annonces × DVF en une requête, comme `market.py`.                                                                                                                                                                                                                                                 |
| Rendu des hexagones         | **Côté serveur** (`h3_cell_to_boundary_wkt`), pas h3-js dans le navigateur                                                                    | Évite un bundler / un CDN. ~2000 cellules par vue, coût négligeable.                                                                                                                                                                                                                                                |
| Vue d'analyse               | **Embedding Atlas tel quel**, alimenté par un export Parquet                                                                                  | Reproduit la capture 1 sans écrire une ligne de front. Le « Copilote marché » est déjà couvert : le MCP dans Claude *est* le copilote.                                                                                                                                                                              |
| Bâtiments 3D / PLU / permis | **Hors périmètre phase 1**                                                                                                                    | On n'a pas la donnée (BDNB ≈ 60 Go, PLU via WFS GPU, permis via Sitadel). À proposer en phase 3 avec le coût disque réel.                                                                                                                                                                                           |


### Données réellement disponibles (vérifié)

```
.cache/dvf/dvf.duckdb        7 214 760 lignes DVF, colonnes lat/lng/price_per_sqm/type_local/…
~/.lbc-cache/listings.db     2 036 annonces (1506 car, 522 for_sale lbc, 5 seloger, 3 fake)
                             2 028 avec lat/lng — colonnes : price, surface, rooms, dpe, ges,
                             property_type, city, insee_code, description, first_seen_at…
                             + tables price_history, kv_cache, spend
Disque : 12 Go libres  (75 % utilisé)  ← plus confortable qu'en début de session
```

APIs déjà branchées et testées dans `mcp_scraper/opendata.py` : Géorisques,
DPE ADEME, INSEE, CRE, ODS. POI via Overpass dans `geo.py`.

---

## 4. Le plan

### Phase 0 — préalable ⚠️

`docker/dvf/build_h3.py` **est écrit mais n'a jamais tourné**. Il écrit une
table `dvf_h3` **dans** `.cache/dvf/dvf.duckdb`. Vérifier la place disque
avant (le fichier fait ~1 Go, la table ajoutée ~50-100 Mo) :

```bash
df -h /
.venv/bin/python docker/dvf/build_h3.py .cache/dvf/dvf.duckdb
```

Il affiche un tableau res / arête / nb cellules / médiane. **Contrôle de
sanité attendu** : ~2 M ventes retenues sur 7,2 M (le reste = multi-lots,
terrains, hors bande 200–30 000 €/m²), et à la res 8 une médiane nationale
plausible (~2 000–2 500 €/m²).

Puis l'appeler depuis `docker/dvf/build_dvf.py` en fin de build pour qu'un
rebuild régénère la grille.

### Phase 1 — la carte (le cœur)

**Arborescence à créer**

```
mcp_scraper/web/
├── __init__.py
├── app.py          # routes Starlette
├── data.py         # requêtes DuckDB (une connexion, DVF + SQLite attaché)
└── static/
    └── index.html  # MapLibre, tout inline (CSS+JS), zéro build
ops/map.sh          # lanceur uvicorn
tests/test_web.py
```

**Endpoints**


| Route                                                               | Rôle                                                                                                                                                                                                                                              |
| ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/cells?res=8&bbox=lng1,lat1,lng2,lat2&metric=median_ppsqm` | Mailles H3 en GeoJSON : `boundary`, `n`, `median_ppsqm`, `p25`, `p75`, `median_price`, `median_surface`, `n_maison`, `n_appart`, `commune`. Résolution auto depuis le zoom si `res` absent (z&lt;9→5, 9-10→6, 11-12→7, 13-14→8, 15-16→9, 17+→10). |
| `GET /api/listings?bbox=&kind=for_sale`                             | Points annonces + `score`, `decote_pct`, `robust_z`, `confidence`, `penalties` (recalculés via `scoring.py` + `market.py`).                                                                                                                       |
| `GET /api/listing/{id}`                                             | Dossier complet : l'annonce, sa cohorte DVF locale (les k ventes voisines, listées comme dans les captures), Géorisques, DPE, POI.                                                                                                                         |
| `GET /api/cell/{res}/{cell}`                                        | Dossier maille : stats + ventes de la cellule + annonces dedans.                                                                                                                                                                                  |
| `GET /`                                                             | `static/index.html`                                                                                                                                                                                                                               |


**Front (`index.html`)** — ergonomie inspirée des captures :

- MapLibre, fond clair par défaut + bascules **Satellite** / **Nuit**
(styles gratuits : `https://tiles.openfreemap.org/styles/liberty` ou
`basemaps.cartocdn.com` pour le sombre ; satellite gratuit = ESRI World
Imagery en couche raster).
- Panneau **COUCHES** flottant à gauche : section MAILLES (colorer par :
Médiane €/m², Nombre de ventes, Prix médian, Surface médiane, Récence),
section ANNONCES (colorer par : Sous-cotation, Prix, €/m², Type, DPE),
superpositions (Géorisques, POI).
- **Légende à 6 classes** par quantiles + « donnée absente ».
- Barre du bas **Cockpit | Couches | Zones**.
- Infobulle maille au survol : `<code commune> / <médiane> €/m² / <n> ventes`.
- Clic → panneau dossier à droite.
- Pied de carte : `z <zoom> · res H3 <r> · clic = détail`.

**Point d'attention** : le score n'est pas stocké en base, il est calculé à
la volée par `detect_underpriced` dans `server.py`. Pour la carte il faut
soit le recalculer par lot (`market.local_markets` accepte déjà N candidats
en une requête — c'est fait pour ça), soit le matérialiser. **Recommandé :
recalcul par lot dans `/api/listings`, borné au bbox** — reste sous 200 ms
pour quelques centaines d'annonces et évite une colonne à invalider.

### Phase 2 — la vue d'analyse

```bash
.venv/bin/pip install embedding-atlas
```

Écrire `ops/atlas.sh` :

1. Exporter les annonces en Parquet depuis DuckDB (titre, description, prix,
/m², surface, commune, type, url, `**sous_cotation` = le score**).
2. `embedding-atlas listings.parquet --text description`
calcule embeddings + UMAP tout seul ; télécharge un modèle
entence-transformers ~500 Mo au premier lancement → vérifier le disque).

Ça donne la capture 1 : nuage, labels de clusters auto, recherche plein
texte, table paginée, coloration par `sous_cotation`. Le copilote existe déjà
via le MCP.

### Phase 3 — à proposer, pas à faire sans accord

Bâtiments 3D + PLU + permis. Chiffrer d'abord le coût disque :

- Bâtiments : `cadastre.data.gouv.fr` (GeoJSON par département) ou **BDNB**
(CSTB) qui pré-joint DPE/DVF/parcelle/risques.
- PLU : WFS du Géoportail de l'Urbanisme.
- Permis : base Sitadel.
- Le « matching annonce ↔ bâtiment à 97 % » de la capture 2 est un problème
de géocodage + surface + nb de pièces : intéressant mais c'est un projet en
soi.

---

## 5. Rappels de contraintes (toujours valables)

- **Ne jamais supprimer `run_mcp.sh`** (lancement via Cloud).
- BrightData : crédits limités, budget journalier persisté en SQLite. La
carte lit la base — **elle ne doit déclencher aucun scrape**.
- Vérifier en live toute modification, livrer un récapitulatif pass/fail.
- `ruff check .` doit rester propre ; 307 tests actuellement au vert
(`.venv/bin/python -m pytest -q`).
- Style : nombreux petits fichiers, fonctions &lt; 50 lignes, pas de mutation,
commentaires qui expliquent le *pourquoi*.

## 6. TODO existant, non traité

`TODO.md` #1 ‼️ **curl_cffi** — l'utilisateur s'en occupe lui-même, **ne pas
l'implémenter**.