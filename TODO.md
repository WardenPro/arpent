# TODO

## Idées retenues pour plus tard (22/12/2026)

L'outil se concentre sur l'immobilier. Choisies par le propriétaire pour après
les quatre chantiers en cours (baisse de prix et suivi des favoris, suivi de
projet d'achat, prix d'offre conseillé, actions depuis le chat) :

- [ ] **Temps de trajet** : filtrer à « 30 min de mon travail » au lieu d'un rayon.
- [ ] **Encadrement des loyers** : signaler un loyer prévu au-dessus du plafond
      légal, dans les villes concernées.
- [ ] **Prêt à taux zéro** dans le budget, avec le zonage ABC officiel des communes.
- [ ] **Dossier PDF d'un bien**, à envoyer à un proche ou à la banque.
- [ ] **Projet partagé à deux** : favoris, notes et étapes communs à un couple.
- [ ] **Double authentification** : le site garde des documents bancaires.
- [ ] **Voitures** : désactivées, pas supprimées. À rallumer si le besoin revient.

## Agents — la suite (décidé le 09/12/2026)

Dans cet ordre, chacun une PR :

- [x] **Mesurer** : tokens lus en cache dans `usage`, coût par agent, taux de
      cache dans l'administration. **#9 gagne ×2, pas ×5 : chiffre SIMULÉ, pas une
      mesure de production.** `scripts/mesure_cache.py` rejoue trois runs à travers
      le vrai code, contre un faux serveur qui applique les règles documentées du
      cache. Aucun appel à l'API réelle : tokens estimés à 3,5 caractères par token,
      tarifs de la skill claude-api.
      - run de spécialiste, 4 appels : ×2,38 à froid ; ×5,55 si son préfixe (outils
        et système) est déjà écrit, c.-à-d. un run récent du même agent (5 min) ;
      - run plein, 8 appels (le plafond d'un tour) : ×3,77 à froid ; ×6,01 préfixe écrit ;
      - agent général, 3 spécialistes consultés, 10 appels : ×1,75 à froid ; ×6,67
        préfixe écrit (chaque spécialiste écrit son propre préfixe).
      Coût simulé à froid, Sonnet 5.5 : ~0,05 $ par run de spécialiste, ~0,08 $
      pour le plein, ~0,13 $ pour l'agent général (chiffres relancés le 24 décembre
      2026). Opus 5.5 : même facteur, coûts doublés.
      La mesure de production viendra du panneau « Coût de l'assistant », sur un mois
      de trafic réel ; ces chiffres ne doivent pas être relus comme une mesure de production.
      Non simulé : les conversations de plusieurs tours, qui relisent l'historique
      entier à chaque tour, là où le facteur peut monter plus haut.
- [x] **Spécialistes sur un modèle moins cher** : `council_model` dans
      `providers.yaml` ; la collecte (outils + résumé) sur le petit modèle, la
      synthèse de l'agent général sur le gros. Fait : sélecteur « Modèle des
      spécialistes » par conversation (`chats.council_model`, migration 0012),
      à défaut `council_model`, à défaut le modèle de la conversation. Le
      provider du council est celui du modèle choisi ; chaque appel est facturé
      à son propre modèle (`usage.model`). Prix relatifs affichés ($ à $$$),
      jamais les prix. Reste, à la mesure : un réglage par spécialiste côté
      admin (`agents.model`), non fait.
      Limite connue : les runs (agents en arrière-plan) et les planifications
      n'ont pas de choix de modèle de spécialistes ; ils prennent le
      `council_model` de la configuration, à défaut le modèle maître.
- [x] **Agents planifiés** (« chaque lundi, refais le point sur Nancy ») : une
      table de planifications, le worker crée les `agent_runs` à l'heure dite.
      Fait : jours, heure et fuseau (Europe/Paris par défaut), une occurrence =
      un run, sans doublon ni rattrapage, quota et file comme à la main, cinq
      planifications actives au plus, coût du dernier run affiché. Reste, à la
      mesure du premier point : le coût estimé *avant* de planifier.
- Pas maintenant : plus d'agents, un conteneur par agent, des agents qui
  exécutent du code (le seul cas qui justifierait un conteneur sans réseau).

## Coût par page — mesuré, à ne pas re-deviner

| canal | par page de 40 annonces | pages utiles (28/07/2026) |
|---|---|---|
| Web Unlocker | **$0,0015** forfait/requête | ~100 % |
| proxy résidentiel | 410 Ko × $8,40/Go = **$0,0033** | **11/83** (13 %) |
| proxy datacenter | $0,0002 en théorie | **0/12** — DataDome refuse l'ASN |

Contre-intuitif et pourtant net : **l'unlocker est le canal le moins cher pour
un balayage de masse**, 2,2× moins que le résidentiel, parce qu'il facture à la
requête et pas au volume. Le résidentiel n'a qu'un avantage, la latence (1-3 s
contre 20-130 s), qui compte pour une recherche interactive et pas du tout pour
un indexeur. D'où la chaîne `auto` : l'unlocker d'abord, le proxy et le
navigateur seulement sur un raté. Un département complet coûte ~$0,5 au lieu de
~$1,2 quand le proxy passait en premier.

## ‼️ PRIORITÉ — le débit, plus le coût

Le coût est réglé : une passe complète sur un département coûte ~$1. Ce qui
coince maintenant est le **temps**, et la cause est mesurée : le pool
résidentiel s'épuise (~60 % de pages utiles au début, **0/20 après ~150
requêtes**), et tout ce qui retombe sur Web Unlocker prend 20 à 130 s par page.
Une passe Haute-Savoie tient donc en 1,5-3 h au lieu de ~20 min.

**Décision du propriétaire, qui remplace la piste « rotation de zone » :
Web Unlocker par défaut partout (le moins cher), et seulement en cas d'échec ou
de page vide : proxy résidentiel, puis navigateur local.** Fait dans la PR
`claude/debit-unlocker-par-defaut` :

- [x] **Chaîne `auto` unlocker → proxy → navigateur partout.** `ops/index.sh`,
      `scripts/bulk_scrape.py` et `scripts/refresh_pool.py` ne sont plus épinglés
      sur l'unlocker. `get_detail` (fiche seule) suit la même chaîne : il lui
      manquait le proxy.
- [x] **Un raté de l'unlocker est défini et testé** (`_is_hit`) : une exception
      ou un délai de 150 s sur la page de recherche, une page de blocage (pas de
      données de recherche), une page vide située dans le total que leboncoin
      annonce, page 1 comprise. Une vraie page « 0 résultat » (`total` explicite
      à zéro), ou une page qui commence après la fin du total, n'est pas un
      raté : ni proxy ni navigateur ne sont appelés pour une réponse vide que
      leboncoin affirme.
- [x] **La route JSON de l'unlocker retombe sur sa page HTML** avant le proxy,
      sur une erreur ou une réponse vide, et n'est plus demandée pour le reste de
      la recherche une fois en échec. Les délais de l'API et de la fiche restent
      ceux de `main` : brd rejoue huit fois un timeout POST, donc 150 s y feraient
      une attente de vingt minutes.
- [x] **Corrigé au passage** : (a) `BudgetExceeded` était avalé par la chaîne,
      et la passe continuait sur le navigateur gratuit au lieu de s'arrêter au
      plafond. **Changement visible** : `search` en `auto` lève désormais
      `BudgetExceeded` au plafond, au lieu de repasser sur le navigateur gratuit ;
      (b) une page 1 de sonde sans total était lue comme une tranche vide, et le
      rapport disait `complete` ; (c) une réponse non JSON de l'API unlocker ne
      déclenchait aucun repli ; (d) le `total: 0` était perdu.
- [x] **Mesure** : le rapport de l'indexeur donne `pages_by_backend` (unlocker,
      proxy, navigateur, échec), et chaque page journalise le backend qui l'a
      servie.

Pistes déjà jugées :

- [x] ~~**Zone datacenter en premier étage.**~~ **Testée le 28/07/2026 :
      inutilisable sur leboncoin.** La zone route correctement
      (`geo.brdtest.com` répond 200, sortie Paris, ASN 203020 HostRoyale) mais
      DataDome refuse l'ASN d'hébergeur : **0 page exploitable sur 12 sessions
      distinctes**, toutes en 403 avec la même page de blocage de 1 005 octets,
      contre 1/4 pour le résidentiel sur les mêmes pages à la même minute. Le
      test complet coûte 12 Ko. Ne pas y revenir sans changement côté
      BrightData (IP dédiées, autre ASN).
- [ ] **Mesurer le profil d'impersonation.** `BRD_IMPERSONATE=chrome131` par
      défaut, non départagé de `chrome124`/`chrome136` : l'A/B est tombé
      pendant que le pool était à 0/20, donc sans signal.
- [ ] **Mesurer le débit réel d'une passe complète sur la chaîne `auto`** :
      `pages_by_backend` et le temps écoulé du rapport d'`ops/index.sh`, un
      département à la fois. C'est la seule mesure qui dit si le temps gagné
      est là.
- SeLoger garde proxy → navigateur : son module a retiré l'unlocker après une
      mesure (GeeTest). Le réactiver là-bas est une décision à part.

## ✅ Fait — `dossier` + `playbook` : le serveur se documente pour l'IA

Vingt-sept outils composables ne font pas une méthode. Demandé « ce terrain à
Fessy, c'est une bonne affaire ? », un modèle en appelle deux, répond avec ça,
et n'apprend jamais que `rga` (retrait-gonflement des argiles), `azi` (zone
inondable) et la séparation terrain à bâtir / champ étaient à un appel de là —
alors que sur du foncier, ce sont elles le prix.

Deux réponses, et la seconde est celle qui compte :

1. `dossier.py` — un appel, sept sources en parallèle (`asyncio.gather`),
   chacune sous `_guard` : timeout 12 s et exception attrapée par source, donc
   Overpass qui tombe dégrade son bloc et rien d'autre. `sources` dit qui a
   répondu, `read_this_first` dit ce que ces chiffres ne peuvent pas trancher,
   `cost` dit ce que ça a coûté — **zéro** sauf `scrape=True`, la seule branche
   payante et jamais prise par défaut.
2. `playbook.py` — le routage, servi trois fois : `FastMCP(instructions=…)`
   (le seul texte qu'un client met devant le modèle *avant* qu'il choisisse),
   l'outil `guide(intent)`, et la ressource `arpent://guide` (qui ne coûte pas de
   contexte à chaque appel). Cinq fiches — terrain, logement, location,
   voiture, zone — chacune : les outils à enchaîner, l'argument facile à rater,
   et les conclusions que la donnée ne permet pas.

Les trois pièges sont écrits noir sur blanc dans les instructions parce que ce
sont ceux qui font répondre à côté sans erreur visible : `kind="car"` manquant
part sur l'immobilier, `property_type` décide de la base de prix (un terrain
passé en `house` se compare à des maisons), et un `score: null` veut dire
« pas assez de comparables », pas « pas d'affaire ».

Ce que le dossier ne tranche jamais : **la constructibilité**. Le zonage PLU
n'est lu qu'au point exact (bloc `parcel`, voir plus bas) ; ailleurs la pénalité
`non_constructible` lit le texte de l'annonce. Dans tous les cas le certificat
d'urbanisme de la mairie est la seule source qui engage la commune, et
`read_this_first` le dit avant les chiffres.

- [x] Le bloc `prices` borne les ventes à ±40 % de la `surface` demandée
      (`market.DEFAULT_SURFACE_BAND`, la bande du détecteur), en une seule
      requête. La bande est une préférence : trop peu de ventes dedans et la
      cohorte entière répond, `surface_filtered` et `read_this_first` le disent.
      Sur un terrain, le tri terrain à bâtir / champ passe avant la bande. La
      surface par défaut (90 / 700 m²) ne borne rien : elle étiquette.
- [ ] **Le détecteur terrain peut encore mélanger terrains et champs.**
      `market._pick` n'a pas l'étape « terrain à bâtir hors bande » de
      `zone_prices` : si terrain à bâtir ∩ bande compte moins de 5 ventes, il
      retombe sur tous les terrains ∩ bande, champs compris.
- [ ] Pas de fiche `immeuble de rapport` — le chantier ci-dessous n'est pas
      fait, autant ne pas router vers un score qui n'existe pas.

## ✅ Fait — modèle de prix auto + ancrage sur la cote

`hedonic.py` : `log(prix) ~ année + km/100 000 + carburant + boîte`, ajusté par
(marque, modèle) en OLS sur les équations normales — p ≤ 8, n ≤ quelques
milliers, donc numpy reste hors des dépendances. Deux passes, la seconde sur
les lignes à moins de 3 σ robustes de la première : une épave à 300 € dans une
cohorte de 40 tord sinon toute la courbe.

Ce que ça change, mesuré sur le fixture : une voiture de 230 000 km affichée à
son prix attendu sortait à **14 % de « décote »** contre la médiane des 20 plus
proches — un écart qui n'était que du kilométrage — et sort à moins de 8 %
contre le modèle. Dans l'autre sens, une vraie affaire à −30 % garde un z > 3.

Le fit est **refusé** plutôt que bricolé si la cohorte est trop mince
(< 25 lignes, ou < 5 par paramètre — les indicatrices tombent avant le fit),
si le coefficient kilométrique sort positif (une cohorte de 30 lignes peut
« démontrer » qu'une voiture prend de la valeur au kilomètre) ou si σ sort de
[2 %, 60 %]. Dans ces cas la médiane des k plus proches reprend la main, et
`reference_model` dit lequel a servi — les deux z ne sont pas la même mesure.

**Ancrage** (`enrich=True`) : la cote externe est comparée à la référence de la
cohorte à son année et son kilométrage médians. L'écart baisse la **confiance**,
jamais le prix attendu — un chiffre scrapé pour une voiture dont on ignore
options et état n'a pas à déplacer un prix, mais il a le droit de dire à quel
point croire une décote mesurée contre une cohorte qui le contredit. Facteur
borné à ×0,5, inactif sous 5 % d'écart, expliqué en clair dans `anchor.note`.

Reste ouvert :

- [x] **Les options et la finition ne sont pas dans le modèle.** Une GTI et une
      Active de même année et même kilométrage sont pour lui la même voiture ;
      l'écart part dans σ. La finition est dans le titre de l'annonce le plus
      souvent — une extraction par modèle serait le prochain gain net.
      → Fait : `trims.extract_trim` (table par marque, mots entiers, la plus
      longue étiquette gagne) et des indicatrices de finition, référence =
      annonce sans finition lue. 10 annonces minimum par finition
      (`MIN_EFFECT_ROWS`) : en dessous, l'indicatrice mangerait le z de l'affaire
      qu'elle contient. Reste : les options isolées (toit, cuir, attelage).
- [x] **La cote lacentrale est elle aussi un prix demandé**, sur une place de
      marché à vendeurs pro. C'est un ancrage de niveau, pas une vérité de
      transaction : seul l'argus (repli actuel) prétend à une cote, et son
      scrape est « best effort ».
      → Fait : chaque cote porte `kind` (`asking_price` / `cote`). Contre un
      prix demandé, une cohorte *en dessous* n'est plus pénalisée (des
      particuliers demandent moins que des pros) ; au-dessus, inchangé.
      Reste : la cote est une médiane toutes finitions, la référence de cohorte
      un prix sans finition — l'écart mesuré dépend du mélange.
- [x] **Un modèle national ignore la géographie.** Le prix d'une Clio bouge peu
      d'une région à l'autre, mais pas de zéro ; une indicatrice de département
      serait mesurable si la base couvrait assez de départements.
      → Fait : indicatrices de département sur une cohorte multi-départements
      (référence = le plus fréquent, 10 annonces minimum). À mesurer sur des
      cohortes réelles : primes et σ ne sont validés que sur données synthétiques.

## ✅ Fait — noter les terrains et les parkings (bases de prix DVF)

Livré : `market.BASIS_BY_TYPE` donne trois bases de comparaison au lieu d'une.

| base | valeur comparée | population DVF | seuil de cohorte |
|---|---|---|---|
| `built` | €/m² habitable | `type_local` = Appartement / Maison, bâti > 0 | 8 ventes |
| `land` | €/m² de **terrain** | `surface_terrain` > 0, sans bâti ni `type_local` | 5 ventes |
| `unit` | prix entier | `type_local` = Dépendance | 5 ventes |

Deux décisions qui font la différence entre un score et un chiffre indéfendable :

- **`nature_mutation` sépare le terrain à bâtir du champ.** Une même requête
  renvoie les deux cohortes (agrégats `FILTER`), et Python retient les « ventes
  de terrain à bâtir » dès qu'il y en a assez ; sinon il élargit aux terrains
  nus et l'annonce le dit (`cohort_scope`). Sans ce tri, dix champs à 3 €/m²
  fixent le prix d'une parcelle viabilisée qui en vaut 120 — mesuré sur le
  fixture, et c'est bien l'ordre de grandeur du réel.
- **`terrain_seul` (×0,05) et `parking_cave` (×0,05) ne s'appliquent plus à leur
  propre type.** Ces pénalités existaient parce qu'un terrain était comparé à
  des logements ; les garder aurait puni le terrain deux fois pour le même fait.
  À la place, `LAND_RULES` ajoute ce qui compte vraiment sur du foncier :
  non constructible (×0,15), loisirs (×0,10), zone inondable (×0,80), non
  viabilisé (×0,80), servitude (×0,90).

Pas de repli communal pour ces deux bases : la cohorte DVF communale et celle
du cache sont en €/m² habitable, donc en l'absence de ventes locales
comparables l'annonce reste **non notée** plutôt que notée contre des
logements. C'est exactement le `null` d'avant, mais assumé et expliqué.

Reste ouvert, et à mesurer avant d'aller plus loin :

- [x] **La surface d'un terrain vient de l'annonce**, jamais vérifiée contre le
      cadastre : une annonce qui affiche la surface plancher constructible au
      lieu de la parcelle fausse le prix unitaire sans que rien ne le signale.
      Une sonde sur les 612 `land` du cache (surface annoncée vs `surface_terrain`
      de la parcelle DVF la plus proche) dirait si le problème est réel.
      → Fait au point exact : `parcel.py` (API Carto, IGN) lit la contenance
      cadastrale et `surface_check` la compare (±15 %, hypothèse). Outil MCP
      `parcel` et bloc `parcel` de `dossier` quand lat/lng sont donnés. Jamais
      sur le point d'une annonce, flouté par leboncoin.
- [x] **Constructibilité : le texte, pas le zonage.** `non_constructible` lit
      l'annonce. Le PLU (phase 3 de la carte) le dirait vraiment.
      → Fait au point exact : zonage PLU/PLUi/POS, carte communale, RNU.
- [x] **API Carto appelée en réel** (09/12/2026, Paris, Brenthonne, Thonon,
      Mende, Le Gault-Saint-Denis) : `contenance`, `typezone`, `is_rnu`
      conformes. Deux corrections tirées de ces réponses : la table `typesect`
      des cartes communales avait 02 et 03 inversés (03 = « non ouvert à la
      construction », un champ en Beauce sortait constructible), et `datappro`
      est vide en pratique — la date d'approbation est lue en repli à la fin de
      `idurba`.

## 🔨 Chantier à part — les immeubles de rapport ne sont pas notables

Même famille que les terrains, cause différente. Mesuré le 28/07/2026 sur le 74 :
**44 immeubles en base**, de 108 000 € à 5 588 000 €, tous avec une surface —
donc la collecte les ramène bien (la passe ne filtre que sur le prix,
`category=9` couvre tout : 642 terrains et 203 parkings sont là aussi). Le
problème est en aval.

`market.DVF_TYPE_LOCAL` contient déjà une entrée `"immeuble": "Appartement"`
que **rien ne produit jamais** : `filters.listing_property_type()` ne peut
renvoyer que `apartment`, `house`, `land`, `parking`, `other`, parce que
leboncoin n'a pas de type « immeuble » (son énumération s'arrête à 5=Autre).
Les 43 immeubles repérables au titre tombent donc en `other` → `None` →
**cohorte DVF non filtrée sur le type**, c'est-à-dire comparés à un mélange de
maisons et d'appartements.

- [ ] **Étiqueter d'abord, noter ensuite.** Reconnaître « immeuble », « de
      rapport » dans le titre/la catégorie et produire `property_type="immeuble"`.
      Utile en soi : ça les rend filtrables dans la carte et le cockpit, ce qui
      est la demande immédiate. 3 lignes dans `_PROPERTY_TYPE_HINTS`, plus une
      re-classification des lignes déjà en base.
- [ ] **Ne PAS mapper `immeuble → "Appartement"` en l'état.** Le prix au m² d'un
      immeuble entier est structurellement 20-40 % sous celui des appartements
      vendus à l'unité (décote de bloc). Contre une cohorte d'appartements, tout
      immeuble correct ressort « sous-coté » pour une raison qui n'a rien à voir
      avec l'affaire — la table le prévoit, et l'appliquer telle quelle
      *fabriquerait* les faux positifs au lieu de les éviter.
- [ ] **Mesurer la décote avant de s'en servir.** DVF distingue les mutations
      multi-lots : comparer le €/m² des mutations à lots multiples au €/m² des
      lots isolés, même secteur, même bande de surface, donne la décote réelle
      au lieu d'un coefficient inventé. Si elle est stable, elle devient le
      facteur d'ajustement ; si elle ne l'est pas, afficher « non notable ».
- [ ] **Vérifier ce que `surface` désigne** sur un immeuble : surface totale
      bâtie ou somme des lots loués ? Les 44 en ont une, aucune n'a été
      confrontée au texte. Un immeuble dont l'annonce donne la surface d'un seul
      plateau fausse le prix unitaire sans que rien ne le signale — même piège
      que la surface Carrez sur les appartements, qui m'a déjà eu ce matin.

**Pourquoi ça vaut le coup.** C'est le seul segment où le rendement locatif est
la raison d'être du bien : un immeuble de rapport s'achète sur son revenu, pas
sur sa décote au m². Les trois sous 300 k€ sont précisément le genre de dossier
que le reste de l'outil ne peut pas voir aujourd'hui.

## Fait — pour mémoire

- [x] **`curl_cffi` évalué et intégré.** En direct sans proxy : 403 DataDome,
      l'IP du serveur est grillée — la piste « coût nul » ne marche pas.
      En revanche, **comme transport du proxy résidentiel** il change tout :
      7/10 pages utiles contre 2/10 pour httpx, mêmes pages, même zone, en
      alternance. C'est l'empreinte TLS/JA3 de httpx qui déclenchait DataDome.
      `proxy_client.py` est donc passé à curl_cffi ; les en-têtes UA/Sec-Ch-Ua
      écrits à la main ont été retirés des adaptateurs (le profil qui produit
      la poignée de main fournit aussi les en-têtes, et un UA qui la contredit
      est pire que pas d'UA).
- [x] **Indexeur de département** (`arpent/indexer/`, `ops/index.sh`) —
      découpage adaptatif en tranches de prix, checkpoint reprenable, rapport
      qui nomme les trous.
- [x] Reprises côté proxy avant d'escalader vers l'unlocker (3 IP de sortie
      différentes ; une page bloquée coûte 1 Ko contre 410 Ko pour une vraie)
      et timeout unlocker porté à 150 s (leboncoin résout un GeeTest
      côté serveur : 16 s, 65 s, 133 s mesurés — 45 s jetait la réponse payée).

- [x] Modèle de classement : pénalités graduées, z-score MAD, comparabilité
- [x] Prix de marché local (k plus proches ventes DVF, 1 requête DuckDB)
- [x] Exclusion des ventes multi-lots DVF (~29 % des lignes)
- [x] Budget BrightData persistant en SQLite, plafond journalier
- [x] `raw_json` (70 % de la base) remplacé par `description`
- [x] `PRAGMA user_version` + migration
- [x] Retries (tenacity) sur les API open data
- [x] `settings.py` — config typée, rapport au démarrage
- [x] Ressources MCP pour les constantes
- [x] datasette (`ops/browse.sh`), timer systemd (`ops/`)
- [x] Grille H3 des ventes DVF (`dvf_h3`, res 5→10) régénérée par le build DVF
- [x] Carte marché MapLibre (`ops/map.sh`) — mailles H3, annonces scorées,
      dossier au clic, cockpit / couches / zones
- [x] Vue d'analyse Embedding Atlas (`ops/atlas.sh` + `scripts/export_atlas.py`)

## À faire quand l'occasion se présente

- [x] **Sauvegarder `~/.arpent/listings.db`** — `./ops/backup.sh`.
      `price_history` est la seule donnée non reproductible du projet : un prix
      non enregistré hier est perdu définitivement, tout le reste se re-scrape.
      Snapshot via l'API `backup()` de SQLite (pas `cp` : la base est en WAL),
      vérifié par `integrity_check` + comptage par table avant de publier
      `listings-latest.db`, avec rotation des 14 derniers.
- [ ] **Planifier `ops/backup.sh`** — pris à la main il périme aussitôt, et le
      timer de refresh écrit deux fois par jour.
- [ ] **Copie hors machine.** `~/arpent-backups/` est sur le même disque
      (`/dev/sda1`) que la base : ça protège d'une migration ratée, d'un bug ou
      d'une suppression, pas d'une panne de disque.
- [ ] **Activer le timer de refresh** (`ops/arpent-refresh.timer`) — le
      worker relit déjà les favoris et les zones des recherches suivies
      (`arpent/worker/prices.py`) ; le timer y ajoute le 74 et le 01. Mesuré
      avant cette relecture : `price_history` porte
      14 359 lignes pour 14 336 annonces, soit **une observation chacune** :
      la vue `price_cuts` ne trouve que 23 mouvements de prix sur toute la
      base, et `days_at_old_price` vaut 0 partout faute de ré-observation.
      Le schéma est prêt (v4 : `last_observed_at` encadre chaque palier de
      prix), il ne manque que des passages réguliers pour le remplir.
      ```bash
      sudo cp ops/arpent-refresh.{service,timer} /etc/systemd/system/
      sudo systemctl enable --now arpent-refresh.timer
      ```
- [ ] **Disque à 95 %.** La fenêtre DVF complète (5 ans) demande ~1,5 Go ;
      la base n'en couvre que 2 (2024-2025, 7,2 M lignes).
- [ ] **`id_mutation` dans le builder DVF.** La détection des ventes
      multi-lots est aujourd'hui une heuristique sur
      (date, prix, commune, voie, numéro). La colonne existe dans le CSV
      geo-dvf et rendrait le filtre exact.
- [ ] **Sonde anti-dérive de parsing.** Les parsers renvoient `None` sur
      champ manquant : le jour où leboncoin change `__NEXT_DATA__`, on
      obtient 0 annonce, ce qui ressemble exactement à un blocage anti-bot.
      Un job qui vérifie « ≥5 annonces ET ≥80 % avec prix » attraperait ça.
- [ ] **Granularité IRIS** en remplacement de la grille lat/lng, si la
      précision par quartier ne suffit plus.
- [ ] **Corps d'annonce dans le cache.** 24 annonces sur 2036 en ont un : une
      page de résultats ne renvoie que le titre. C'est ce qui limite le
      clustering sémantique de la vue d'analyse (le texte embeddé est composé
      à partir des champs structurés en attendant). Un enrichissement par
      `get_listing` coûte un fetch de détail par annonce — donc du crédit
      BrightData, à arbitrer.
- [ ] **Phase 3 de la carte : bâtiments 3D, PLU, permis.** Ce que montrent les
      captures de référence et qu'on n'a pas en local :
      - bâtiments + id RNB : `cadastre.data.gouv.fr` par département, ou la
        **BDNB** (CSTB) qui pré-joint DPE / DVF / parcelle / risques (~60 Go,
        à chiffrer avant de s'engager — le disque est à 85 %) ;
      - zonage PLU : WFS du Géoportail de l'Urbanisme ;
      - permis de construire : base Sitadel.
      Le rattachement « annonce ↔ bâtiment à 97 % » des captures est un
      problème de géocodage + surface + nombre de pièces : un projet en soi.
- [ ] **Lignes du comparateur de zones qu'on ne peut pas remplir.** Le panneau
      « Zones comparables » de la référence aligne douze mesures ; on en sert
      cinq (prix P25/médiane/P75, évolution annuelle, volume, mix
      maisons/appartements, surface médiane) et laisse les autres de côté
      **faute de la donnée**, pas faute de place :
      - ~~loyers et rendement~~ : **faits** — `yields.py`, la métrique de maille
        « Rendement brut », la ligne du comparateur et l'outil `rental_yield`
        les calculent depuis nos annonces `rental` et DVF. Ce qui reste est de
        la couverture : les locations ne sont en cache que pour le département
        74, donc partout ailleurs la ligne est vide faute de loyers, pas faute
        de code (`ops/index.sh <dept> for_rent`) ;
      - négociation (écart prix affiché → prix signé) : demande d'apparier
        annonce et vente DVF, donc le rattachement au bâtiment de la phase 3 ;
      - tension et vacance : Filocom / RPLS, données soumises à convention ;
      - revenus (Filosofi), taxe foncière (REI/DGFiP), médecins (SNDS/Ameli) et
        sécurité (SSMSI) : trois jeux open data distincts à agréger sur la
        maille — faisables, chacun un petit chantier d'ingestion.
      La règle tenue jusqu'ici : une ligne vide qui promet une mesure est pire
      que son absence.
