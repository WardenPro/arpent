"""How to use this server, written for the model that has to choose.

A tool list is not a method. An LLM handed twenty tools and a question like
"un terrain constructible à Fessy, c'est une bonne affaire ?" will call two of
them, answer from those, and never learn that the flood zone, the clay
shrink-swell map and the plot-vs-field distinction were one call away.

So the routing lives here, in one place, served three ways:

* `instructions()` goes into `FastMCP(instructions=...)`, which clients put in
  front of the model before it picks anything;
* the `guide` tool returns a playbook for one intent, for clients that only
  speak tools;
* `arpent://guide` serves the same as a resource, which costs no tool-description
  context on every call.

Rules, not prose: each playbook says which tools, in what order, with the
argument that is easy to get wrong and what the answer cannot mean. Keep it
that way — this file is read by a model on a token budget, and every sentence
that does not change a decision is a sentence that pushes out one that would.
"""
from __future__ import annotations

import re

from . import cars
from .trims import _BRANDS as CAR_BRANDS

# Kept short on purpose: this text is prepended to a client's context on every
# session. The details live in the playbooks, one fetch away.
# `<cars>` and `<no-cars>` passages depend on ARPENT_CARS: read the text through
# `instructions()`, never as is.
_INSTRUCTIONS = """\
Scraper + analyse immobilier<cars>/auto</cars> en France (leboncoin, SeLoger, DVF, ADEME,
Géorisques, INSEE). Deux familles d'outils : ceux qui **lisent** des données
locales ou ouvertes (gratuits, illimités) et ceux qui **scrapent** leboncoin
(payants, ~0,0015 $/page — voir `scrape_backends` pour la dépense du jour).

Pour **trouver des annonces**, appelle **`search_cache`** d'abord : il cherche
dans les annonces déjà indexées, gratuitement, avec filtres, mots-clés
(« vue mer ») et la décote de chacune. `search` (payant) seulement si le cache
ne couvre pas la zone et que l'utilisateur veut du direct. Une zone déjà
cherchée il y a moins de 5 jours est servie sans frais par `search` lui-même
(`source: "cache"`, âge dans `freshness`) : `refresh=true` seulement si
l'utilisateur demande explicitement les annonces du jour.

Pour toute question du type « ce bien / cette zone, ça vaut quoi ? », appelle
**`dossier`** en premier : un seul appel lance en parallèle les prix DVF sur la
bonne base, les risques Géorisques, le DPE de la commune, le rendement locatif,
les POI et les annonces déjà en cache. Il ne scrape rien sauf si on le lui
demande (`scrape=true`). Enchaîne ensuite avec les outils ciblés sur ce que le
dossier a signalé.

<cars>Trois</cars><no-cars>Deux</no-cars> pièges qui font répondre à côté :
<cars>1. **Une voiture se cherche avec `kind="car"`** dans les filtres de `search`.
   Sans ça la requête part sur l'immobilier et ne renvoie rien d'exploitable.
2</cars><no-cars>1</no-cars>. **`property_type` décide de la base de prix** : un logement se compare au m²
   habitable, un `land` au m² de *terrain*, un `parking` au prix entier. Passer
   `land` en `house` compare une parcelle à des maisons et ne renvoie rien.
<cars>3</cars><no-cars>2</no-cars>. **Un `null` est une réponse.** Score absent = pas assez de comparables, pas
   « pas d'affaire ». Les outils disent toujours sur quelle population ils ont
   mesuré (`basis`, `cohort_scope`, `reference_model`, `caveats`) : cite-le.

Pour **« combien je peux acheter / louer ? »**, appelle `borrowing_capacity`
(ou `rent_capacity`) : le budget est calculé, jamais estimé de tête. Cite ses
hypothèses, notamment brut ou net. Pour un **cash-flow locatif** (impôt,
impayés, vacance), `rental_cashflow` : il calcule même avec seulement le prix
et le loyer, en annonçant ses hypothèses par défaut. Le cash-flow d'une
annonce part de ses chiffres : `listing_facts(listing_id)` les lit, lot par
lot avec leur passage, à passer en `lots`. Pas de loyer dans
l'annonce : `rent_estimate(insee|city, property_type, surface, rooms)` le
donne pour toute commune de France (Carte des loyers, charges comprises) ;
plusieurs biens d'une commune en un seul appel avec `items`.

**« Combien proposer ? »** pour une annonce : `offer_advice(listing_id)`, jamais
un prix d'offre ni un pourcentage de négociation de ta part.

`guide(intent)` donne la marche à suivre par intention : `terrain`, `logement`,
`location`, <cars>`voiture`, </cars>`zone`, `budget`. `guide()` les liste toutes.<no-cars>

Ce serveur ne couvre que l'immobilier. Si on te demande un véhicule, dis-le
simplement, sans lancer de recherche.</no-cars>
"""

_TERRAIN = """\
# Chercher / évaluer un TERRAIN

1. `dossier(place="<commune ou code postal>", property_type="land",
   surface=<m² visés>)` — un appel, tout en parallèle :
   prix DVF des terrains autour (et le tri **terrain à bâtir vs terrain nu**,
   40x d'écart), risques, DPE de la commune, rendement, POI, annonces en cache.
2. Lis d'abord `read_this_first` puis `risks` : sur du foncier, ce sont les
   risques qui font le prix.
   - `rga` = retrait-gonflement des argiles → fissures de fondation, surcoût
     de construction réel (étude de sol G2 obligatoire en zone forte) ;
   - `azi` / `tri` = zone inondable → constructibilité et assurance ;
   - `icpe` = site industriel classé à proximité ;
   - `radon` = ventilation renforcée en zone 3.
3. `prices.scope` dit contre quoi le €/m² a été mesuré. « terrain nu, tous
   usages » veut dire que DVF n'avait pas assez de ventes de terrain à bâtir
   autour : le chiffre mélange des champs et des parcelles viabilisées, donc
   il ne vaut que comme ordre de grandeur.
4. Pour classer des annonces réelles : `search(filters={"kind":"for_sale",
   "property_type":"land", "city":…})` puis `detect_underpriced(city=…,
   property_type="land")`. Le second note au m² de terrain et refuse de noter
   plutôt que de comparer à des logements.

5. **Constructibilité et cadastre : seulement au point exact.** Si tu connais le
   point exact de la parcelle (un repère posé dans le terrain, ou une référence
   déjà fiable), appelle `parcel(lat=…, lng=…, surface=<m² de l'annonce>)` :
   parcelle (`idu`, contenance), zonage PLU / carte communale / RNU, contrôle de
   surface. `dossier(lat=…, lng=…, property_type="land")` fait la même lecture
   dans son bloc `parcel`.
   - **Jamais avec le point d'une annonce** : leboncoin le floute (centre de
     commune, ou décalage de plusieurs centaines de mètres), et le cadastre
     renverrait la parcelle d'un voisin. Sans point exact, `dossier` renvoie
     `parcel: {skipped: …}` au lieu de lire le cadastre.
   - `zoning.constructibility` dit ce que le document dit *à ce point* ;
     `zoning.zone` et `zoning.approved` permettent de le citer.
   - `surface_check.verdict` est un signal à vérifier (surface plancher affichée
     à la place du terrain, lot détaché, plusieurs parcelles vendues ensemble),
     jamais une preuve que l'annonce est fausse.

6. **Combien proposer** pour une annonce : `offer_advice(listing_id)`, jamais un
   prix de ta part. Il refuse sans assez de ventes de terrains à bâtir :
   donne alors `reason`, pas un chiffre.

À NE PAS conclure :
- **La constructibilité n'est vérifiée que si `parcel` a répondu.** Sinon, la
  pénalité `non_constructible` lit seulement le *texte de l'annonce* : un terrain
  sans mention peut être inconstructible. Dans tous les cas, le certificat
  d'urbanisme (CU) de la mairie est la seule réponse qui engage la commune.
- **Une zone U n'est pas une garantie** : ni de viabilisation, ni d'absence de
  servitudes ; le PLU peut aussi être en révision.
- **La surface vient de l'annonce**, jamais du cadastre : si le vendeur affiche
  la surface plancher constructible au lieu de la parcelle, le €/m² est faux.
  `surface_check` la compare à la contenance cadastrale quand le point exact est connu.
- Viabilisation, servitudes et bornage ne sont dans aucune donnée ouverte ici.
"""

_LOGEMENT = """\
# Chercher / évaluer un LOGEMENT (maison, appartement)

1. `dossier(place=…, property_type="house"|"apartment", surface=<m²>)`.
2. `detect_underpriced(city=…, property_type=…)` pour classer les annonces :
   le score est un z robuste contre les **k ventes DVF les plus proches**
   (~200-700 m en ville), pas contre la médiane communale — celle-ci masque un
   facteur 2 entre deux quartiers de la même ville.
3. Lis `penalties` avant `decote_pct`. Une décote de 60 % est presque toujours
   un viager, une nue-propriété, une vente à terme (le prix affiché est le
   bouquet) ou un lot mal étiqueté ; chaque pénalité cite le texte qui l'a
   déclenchée.
4. `seller_discount` dit si le vendeur a déjà baissé, de combien et depuis
   quand : « baisse ancienne, prix figé depuis » est le meilleur signal de
   négociation disponible.
5. **Combien proposer** : `offer_advice(listing_id)` donne la première offre,
   l'offre visée et le plafond, à partir des ventes proches. Ne les calcule ni
   ne les ajuste jamais toi-même : la baisse déjà faite, le DPE et l'attente y
   sont déjà traités. `works=<montant>` seulement si la personne ou un devis
   donne le montant ; sinon dis que les travaux ne sont pas comptés. Une ligne
   `assumed` est une hypothèse, pas une mesure : dis-le. `status: "refused"` :
   donne `reason`, sans avancer de prix à la place.
6. Compléments utiles : `dpe(address=…)` pour l'étiquette réelle,
   `georisques`, `pois(category="primary_school"|"supermarket"|…)`,
   `electricity_tariff` pour chiffrer le chauffage.

À NE PAS conclure : un `score: null` n'est pas « au prix du marché », c'est
« pas assez de ventes comparables » (typique d'un bien atypique ou rural).
"""

_LOCATION = """\
# LOCATION et RENDEMENT

1. `rental_yield(city=…)` — loyer médian €/m² × 12 / prix de vente médian €/m².
   Les deux côtés viennent avec leur taille d'échantillon ; lis `caveats`.
   Moins de 3 locations en cache : le loyer vient de la Carte des loyers
   (`rent_source`, `reference`), jamais un rendement inventé.
   Un **meublé** se loue plus cher qu'un non meublé : `by_furnishing` donne
   les deux côtés, le chiffre principal les mélange et le dit. La personne
   parle d'un meublé ou d'un non meublé → `furnished=true|false`, ici comme
   dans `search_cache` et `rent_estimate`. Dis toujours lequel tu cites.
2. `dossier(place=…)` porte le même rendement, avec les risques et le DPE.
3. Le rendement est **brut** et c'est un **plafond** : loyers *demandés* contre
   prix *signés*, charges parfois comprises dans le loyer affiché, et ni taxe
   foncière ni vacance ni gestion dans ces données. Ne le présente jamais comme
   un rendement net.
4. **Cash-flow** d'un bien précis : `rental_cashflow(price, rent_monthly, …)`
   avec tout ce que la personne a donné (mensualité, charges, taxe foncière,
   régime, tranche) ; le reste prend une valeur par défaut listée dans
   `defaults_used`. Calcule d'abord, ne demande qu'après : cite `summary`,
   les `assumptions`, chaque `warnings`, puis dis quels chiffres réels
   préciseraient le plus le résultat. **Pas de loyer donné** →
   `rent_estimate(insee=…, property_type=…, surface=…, rooms=…)`, puis
   `estimate.rent_monthly` comme loyer. Plusieurs biens d'une commune : UN
   appel avec `items=[{id, surface, rooms}, …]`, jamais un appel par bien.
   C'est un loyer d'annonce **charges comprises** et **non meublé** ; en
   meublé, `furnished=true` lui ajoute une prime : cite `premium.pct` et son
   origine (mesure locale ou moyenne nationale), et ne donne pas de
   fourchette. Passe
   aussi les charges de copropriété de l'annonce (`co_ownership_annual`), dis
   d'où vient le loyer et donne la fourchette (`low`–`high`). Ne t'arrête
   jamais faute de loyer.
   **Meublé ou non** : dis au calcul à quel état correspond le loyer
   (`furnished`, lu dans `listing_facts` ou donné par la personne) ; les
   régimes nu et LMNP sont alors comparés chacun avec son loyer. Inconnu : ne
   le devine pas, laisse-le absent et cite la réserve.
   **Loyer charges comprises** (« CC », ou un total qui additionne des loyers
   HC et CC) : le total en `rent_monthly`, les charges qu'il contient en
   `rent_charges_monthly` — elles ne sont pas un revenu. Montant inconnu :
   dis-le, et cite-le parmi les chiffres à obtenir. Un loyer de
   `rent_estimate` est toujours dans ce cas. **Immeuble entier**
   (plusieurs logements vendus ensemble) : `units=<nombre de logements>`,
   l'assurance et l'entretien par défaut sont alors ceux d'un immeuble. Ce
   nombre vient de l'annonce ou de la personne : jamais déduit des pièces, de
   la surface, ni de ce qu'on « pourrait » y créer. L'annonce ne le dit pas :
   `property_type="building"` sans `units`, et demande-le. Un **local
   commercial** n'est pas un logement : un lot `kind: "local"`, un loyer de
   bail commercial (`rent_estimate` ne vaut que pour un logement), jamais de
   LMNP. Loyer estimé d'un immeuble : un appel par logement avec SA surface,
   jamais la surface totale ; des surfaces de l'annonce qui ne s'additionnent
   pas se disent.
   **Maison** (annonce de maison) : `property_type="house"` — pas de
   copropriété, mais assurance et entretien d'une maison. **Travaux** :
   `works_cost=<montant>` dès que l'annonce ou la personne en annonce, ou
   qu'un DPE G (interdit à la location depuis 2025) ou F (à partir de 2028)
   impose une rénovation pour louer ; montant inconnu : calcule sans, dis que
   les travaux manquent au calcul et demande un devis. `works_financed=false`
   s'ils sont payés comptant.
   Au réel, ils créent un déficit foncier imputé sur le revenu global la
   première année : compare les régimes (`regimes`).
   **Taxe foncière non donnée** : passe `insee=…` et `surface=…` (m² de tous
   les logements), à `rental_cashflow` comme à chaque bien de la carte
   `present_cashflow` ; elle est alors estimée sur les taux de la commune
   (`property_tax_estimate`) au lieu d'un mois de loyer. C'est une
   estimation : cite sa fourchette et demande l'avis de taxe foncière.
   **Une annonce précise** (immeuble, « vendu loué », appartement et garage),
   ou chacun des immeubles d'une sélection :
   `listing_facts(listing_id)` D'ABORD — il lit dans le texte les loyers par
   lot (HC ou CC), garages et caves loués, charges, taxe foncière, nombre de
   logements, locaux commerciaux (`shops`), travaux annoncés (`works`),
   chacun avec sa `quote`. Ce sont des règles : elles oublient ce qui est dit
   autrement. **Lis donc toi-même toute la `description`** et passe `reading`
   au calcul et à la carte : `units` (logements qui existent : « 3 T2 et 1
   T3 » en fait 4), `shops` (« ancienne boulangerie » en est un),
   `property_tax_annual`, `works`, chacun avec sa `quote`, le passage exact.
   Le site vérifie chaque passage ; ce que l'annonce ne dit pas reste absent,
   jamais deviné. Deux lectures qui diffèrent : la carte le signale, dis-le.
   Des travaux sans montant (« toiture à prévoir ») :
   dis-le dans ton avis et demande un devis. Passe `lots` tels quels avec
   `listing_id` (plus `units`, `property_tax_annual`), et complète les lots
   que l'annonce ne chiffre pas avec `source: "estime"` (`rent_estimate`) ou
   `"utilisateur"`. Ne recopie ni n'additionne jamais un loyer toi-même : un
   lot « annonce » dont la quote n'est pas dans l'annonce, ou ne contient pas
   son montant, est refusé. Chaque point de `unclear` (loyer CC sans ses
   charges, loyer estimé, total qui ne fait pas la somme des lots) se dit,
   il ne se tranche pas.
5. Puis donne ton avis d'investisseur : l'opération tient-elle, ce qui la
   fragilise (vacance, travaux, DPE), le régime fiscal le plus favorable, ce
   que tu négocierais. Les outils chiffrent, c'est toi qui juges. Un prix
   d'offre vient de `offer_advice(listing_id)` ; un immeuble entier n'en a pas.
6. Les locations ne sont en cache que pour les départements déjà indexés. Un
   `rents.n = 0` veut dire « pas de données ici », pas « pas de marché » :
   `rent_estimate` couvre toutes les communes, et
   `./ops/index.sh <dept> for_rent` collecte les annonces.
"""

_VOITURE = """\
# Chercher / évaluer une VOITURE

1. `search(filters={"kind":"car", "brand":…, "model":…, …})` — **`kind="car"`
   est obligatoire**, c'est lui qui sélectionne la catégorie Voitures.
2. `detect_underpriced_cars(brand=…, model=…)` pour le classement. La référence
   est un **modèle de prix ajusté** (`log(prix) ~ année + km + carburant +
   boîte`) quand la cohorte le permet, sinon la médiane des k plus proches —
   `reference_model` dit lequel, et les deux z ne sont pas la même mesure.
   Cite `expected_price` et `expected_range`, pas seulement la décote.
3. `enrich=true` ajoute la cote externe (lacentrale, repli argus) et
   `anchor.bias_pct` : c'est la seule chose qui voie le *niveau* du marché
   local. Un biais positif veut dire que toute la cohorte demande trop, donc
   que les décotes mesurées contre elle sont moins fiables — le facteur baisse
   la confiance, jamais le prix attendu. Coût : un fetch par résultat.
4. Les accents sont facultatifs : `Citroen` = `Citroën`, `electrique` =
   `Électrique`, des deux côtés.

À NE PAS conclure : les options et la finition ne sont pas dans le modèle (une
GTI et une Active de même année/km sont la même voiture pour lui, l'écart part
dans σ). Une décote de 60 % sur une auto est une épave, un véhicule gagé ou un
export : lis `penalties`.
"""

_ZONE = """\
# Comparer des ZONES / des quartiers

1. `dossier(place=…, insee=…)` par zone, puis compare les blocs `prices`,
   `risks`, `yield`, `living`, `pois`. Code INSEE inconnu : `insee_lookup`
   d'abord, sans lui `yield` et `living` manquent.
   `living` répond à « on y vit bien ? », « c'est sûr ? », « l'hôpital est
   loin ? » : rang parmi les communes de même taille, délinquance enregistrée,
   urgences et maternité les plus proches. Ce rang est celui d'Arpent, pas un
   classement officiel : dis-le, et compare un taux à `peers_rate`, jamais
   seul. `published: false` : moyenne du département, pas un chiffre de la
   commune. `rank: null` : donne `unranked`, n'invente pas de rang.
   `living.mafrance` : deux classements d'un autre site, à citer sous son nom,
   jamais mélangés au rang d'Arpent.
2. `dvf_stats` / `opendata_market` pour la commune entière, `dvf` pour les
   transactions ligne à ligne.
3. La carte (`./ops/map.sh`) fait ça visuellement : mailles H3, comparateur de
   trois zones, rendement brut par maille. Elle lit les mêmes données que ces
   outils et ne scrape jamais.
4. Une médiane communale n'est pas un prix de quartier : à Nancy, 1 614 €/m² à
   Haussonville contre 3 371 € autour de Stanislas pour une médiane communale
   de 2 521. Préfère toujours le rayon le plus fin qui garde assez de ventes.
"""

_BUDGET = """\
# Partir d'un BUDGET (« 22 ans, 3 800 brut, je travaille à Boulogne »)

1. `borrowing_capacity` (achat) ou `rent_capacity` (location) avec le revenu
   tel que donné : **précise `income_basis`** — « brut » et « net » diffèrent
   d'environ 20 %. Statut inconnu → `non_cadre` et dis-le. Aucun apport cité →
   0, et signale que l'apport couvre d'habitude les frais.
2. Annonce le chiffre avec son `summary`, puis les `assumptions` en une phrase
   et chaque `warnings`. Ne recalcule rien toi-même.
3. Zone : le lieu de travail donne le centre ; `geocode` puis un rayon (10 km
   en ville, 25 km ailleurs). Plusieurs communes possibles → compare-les avec
   `dossier` ou la carte avant de chercher.
4. `search_cache(price_max=price_max, near_lat, near_lng, radius_km,
   sort="discount")` ; en location `kind="for_rent"` et `price_max=rent_max`.
5. Présente quelques annonces et dis combien il y en a en tout ; cache vide =
   « pas encore indexé ici », jamais « rien sur le marché ».
6. Achat pour louer : `rental_cashflow(price, rent_monthly,
   monthly_payment=<celle de borrowing_capacity>)` donne le cash-flow après
   impôt, impayés et vacance, même s'il manque des chiffres (hypothèses
   listées). Loyers d'une annonce → `listing_facts(listing_id)` puis `lots`.
   Loyer inconnu → `rent_estimate(insee=…, surface=…)` d'abord
   (`items` : tous les biens d'une commune en un appel).
   Puis donne ton avis sur l'opération.
"""

PLAYBOOKS: dict[str, str] = {
    "budget": _BUDGET,
    "terrain": _TERRAIN,
    "logement": _LOGEMENT,
    "location": _LOCATION,
    "voiture": _VOITURE,
    "zone": _ZONE,
}

# What a caller is likely to type → the playbook it means. Folded, and matched on
# whole words, then on how a word starts: "constructibles" lands on `terrain`.
ALIASES: dict[str, str] = {
    "terrain": "terrain", "terrains": "terrain", "land": "terrain",
    "parcelle": "terrain", "constructible": "terrain", "inconstructible": "terrain",
    "foncier": "terrain",
    "logement": "logement", "maison": "logement", "appartement": "logement",
    "appart": "logement", "house": "logement", "apartment": "logement",
    "immo": "logement", "achat": "logement", "vente": "logement",
    "location": "location", "colocation": "location", "louer": "location",
    "loyer": "location", "rendement": "location", "rental": "location",
    "yield": "location",
    "voiture": "voiture", "auto": "voiture", "autos": "voiture",
    "automobile": "voiture", "cars": "voiture", "vehicule": "voiture",
    "zone": "zone", "quartier": "zone", "commune": "zone", "ville": "zone",
    "comparer": "zone", "carte": "zone",
    "budget": "budget", "emprunt": "budget", "emprunter": "budget",
    "pret": "budget", "salaire": "budget", "capacite": "budget",
    "financement": "budget", "mortgage": "budget",
}
# Never the start of a longer word: « autour », « autorisation », « autoroute ».
_WHOLE = frozenset({"auto", "autos", "cars"})
# Mean a car on their own, but not in a sentence, where « car » is a conjunction and
# « une bonne occasion » any good deal: there, something else must say it is a vehicle.
_WEAK = frozenset({"car", "occasion", "occasions"})
_FILLER = frozenset({"a", "the", "used", "d"})
_VEHICLE = frozenset(CAR_BRANDS) | {"diesel", "kilometrage", "citadine", "berline", "suv"}


def instructions() -> str:
    """What a client puts in front of the model, for what this server covers."""
    return cars.text(_INSTRUCTIONS)


def playbooks() -> dict[str, str]:
    """The sheets offered: not the car one while cars are switched off."""
    return {k: v for k, v in PLAYBOOKS.items() if k != cars.SHEET or cars.enabled()}


def resolve(intent: str) -> str | None:
    """Playbook key for whatever the caller typed, or None. A word that names a
    car still answers `voiture` while they are switched off: `guide` then says so."""
    from .text import fold

    words = re.findall(r"[a-z0-9]+", fold(intent))
    for w in words:
        if w in ALIASES:
            return ALIASES[w]
    for key, target in ALIASES.items():
        if key not in _WHOLE and any(w.startswith(key) for w in words):
            return target
    # Last, so that any real-estate word above wins: « maison car trop petit ».
    said = set(words)
    if said & _WEAK and (said <= _WEAK | _FILLER or said & _VEHICLE):
        return cars.SHEET
    return None


def guide(intent: str | None = None) -> dict:
    """The playbook for `intent`, or the index when nothing recognisable."""
    offered = playbooks()
    key = resolve(intent) if intent else None
    if key in offered:
        return {"intent": key, "playbook": offered[key],
                "other_intents": sorted(set(offered) - {key})}
    return {
        **({"error": cars.REFUSED} if key else {}),
        "intents": sorted(offered),
        "how_to_use": instructions(),
        "hint": "guide('terrain') pour la marche à suivre d'une intention",
        **({"unrecognised": intent} if intent else {}),
    }
