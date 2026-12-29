# Plan — Site web complet + assistant IA branché sur le MCP + batterie de tests CI

## État d'avancement (au 2026-12-09)

| Lot | Contenu | État |
|---|---|---|
| 0 | Fondations : API FastAPI, coque React, CI éclatée, docs tests et menaces | ✅ fait (lots 0 à 3 fusionnés par la PR #6, CI GitHub verte) |
| 1 | API annonces v1, photos (migration v5), `search_cache`, proxy d'images | ✅ fait |
| 2 | Coque complète + explorateur d'annonces + fiche annonce + voix | ✅ fait |
| 3 | Comptes, favoris, recherches, vues récentes, audit | ✅ fait |
| 4 | Passerelle IA (providers.yaml façon opencode) + pont MCP + `borrowing_capacity` | ✅ fait |
| 5 | Interface de chat, vue scindée « Ouvrir à droite » | ✅ fait — MVP complet |
| 6 | Carte (choroplèthe communes, 3D, satellite ; ensoleillement en 6b) | ✅ fait (6b ensoleillement reporté, optionnel) |
| 7 | Agents | ✅ fait |
| 8 | Documents | ✅ fait |
| 9 | Notifications et alertes (worker) | ✅ fait |
| 10 | Accueil, quotas « Votre mois », admin, Tarifs | ✅ fait |
| 11 | Déploiement Docker/Caddy, release, tests nightly (k6, ZAP, chaos, mutation) | ✅ fait — plan terminé (restes optionnels ci-dessous) |
| 12 | Rétrospective : fiabiliser et sécuriser (voir la section suivante) | ✅ fait (12a #21, 12b #22, 12c #30) |
| 13 | README vitrine avec captures du produit (voir « Lot 13 ») | ✅ fait (#31) |
| 14 | BrightData depuis le site : identifiants chiffrés, recherche en direct pour les admins (voir « Lot 14 ») | ✅ fait (#32) |
| — | Devcontainer pour Coder (Unraid) | ✅ fait (#33) |
| 15 | Héberger lbc dans l'espace Coder pour des tests (voir « Lot 15 ») | à faire |
| 16 | Documents en base de connaissances : mémoire de l'assistant, cherchée par grep (voir « Lot 16 ») | ✅ fait |
| 17 | Vue scindée façon explorateur, rail d'icônes replié, graphiques dans le chat (voir « Lot 17 ») | ✅ fait |

## Lot 17 — Vue scindée, rail d'icônes, graphiques dans le chat

### Ce qui est fait
- **Vue scindée** : le panneau de droite est l'explorateur lui-même
  (`Explorer`, sorti d'`ExplorerPage`) avec un état local, pas celui de
  l'URL : chercher à droite n'emmène pas la conversation ailleurs.
  - Il s'ouvre sur la sélection : « N annonces choisies par l'assistant »,
    triables sur place (« Pertinence » = l'ordre de l'assistant).
    « Voir toutes les annonces » montre toute la recherche dont elles
    viennent, avec pastilles, filtres, tri et carte.
  - Annonces en lignes (grande photo et vignettes à gauche, texte à droite)
    selon la largeur du panneau (`@container`), en cartes s'il est étroit.
  - Sur écran large, il s'ouvre seul quand l'assistant présente des
    annonces, et replie la barre latérale (`lib/shell.ts`). Le bouton de la
    carte dit « Ouvert à droite » et referme. Sur téléphone, il couvre la
    conversation.
- **Barre repliée** : un rail d'icônes (Accueil, Nouveau chat, Documents,
  Annonces, Carte, Agents, Favoris, Recherches, Notifications avec pastille,
  Tarifs, compte), chaque icône nommée et titrée. Favoris et Recherches
  déplient la barre, ce sont des listes.
- **Graphiques** :
  - `present_price_chart` (outil d'interface) : l'assistant nomme une ville
    et le site mesure lui-même, sur DVF, le prix médian au m² par trimestre
    (`tools/price_history.py`). Même population que la carte. Un trimestre
    de moins de 5 ventes est un trou, pas une estimation. Deux vues : la
    ville et son département, puis ses arrondissements (Paris, Lyon,
    Marseille) ou ses communes voisines. L'outil renvoie au modèle les
    derniers chiffres et l'évolution, qu'il cite tels quels.
  - `present_chart` : barres ou courbe de chiffres déjà obtenus par les
    outils, source obligatoire.
  - `ChartBlockView` : SVG sans bibliothèque. Une couleur par série, dans un
    ordre fixe validé pour les daltonismes en clair et en sombre
    (`--series-N`). Légende avec valeur et évolution, réticule à la souris
    et aux flèches, tableau « Voir les données ».

## Lot 16 — Documents en base de connaissances

### Contexte
Au lot 8, un PDF ne servait qu'à la conversation où on le joignait. Le
propriétaire veut une base documentaire : bulletins de salaire, fiche
d'emprunt, offre de prêt, relevés… que l'assistant connaît dans **toutes**
les conversations, sans qu'on lui redise sa situation.

### Ce qui est fait
- **Modèle** (migration 0008) : `documents.memory`, `category`
  (`revenus`, `financement`, `epargne`, `bien`, `autre`) et `note` (200
  caractères, nettoyée). Les documents déjà envoyés restent hors mémoire.
- **API** : `POST /api/v1/documents` prend `memory` (faux par défaut : un
  PDF joint depuis le chat ne s'y ajoute pas) ; la catégorie est devinée
  par les mots du nom et des premières pages (`documents/categories.py`) ;
  `PATCH /api/v1/documents/{id}` change mémoire, catégorie et note.
- **Assistant** (`assistant/memory.py`) : un bloc `<memoire>` en tête du
  premier message rejoué, cadré comme donnée (T1) et jamais dans le prompt
  système. C'est un **catalogue**, sans le texte : id, nom, catégorie, note,
  pages et lignes de chaque document, ou « illisible ». Cent documents y
  tiennent en quelques lignes de contexte.
- **Grep** (`assistant/attachments.py`) : l'assistant va chercher ce qu'il
  lui faut avec deux outils du site, limités aux documents joints à la
  conversation et à ceux en mémoire :
  - `grep_documents` renvoie chaque ligne qui contient le texte, avec le
    document, la page, le numéro de ligne et les lignes autour (`12:` la
    ligne trouvée, `11-` le contexte, comme `grep -C`). Majuscules, accents
    et espaces sont ignorés, `|` sépare des variantes, le reste est littéral.
    Pas d'expression régulière venue du modèle : une expression
    pathologique bloquerait le serveur, et une page piégée pourrait
    l'écrire. Le coût est borné : 30 lignes montrées, 2 000 comptées par
    document, 300 caractères par ligne ;
  - `read_document` lit une partie, ou 80 lignes à partir d'une ligne
    donnée par le grep (comme `sed -n`).
- **Pages** : l'extraction sépare les pages par une ligne contenant un saut
  de page (`\f`), pages vides comprises, pour que l'assistant cite
  « page 2 ». Les PDF envoyés avant ce changement n'ont pas de numéro de
  page tant qu'ils ne sont pas renvoyés ; ils restent cherchables.
- **Page Documents** : rangée par catégorie, résumé « Mémoire de
  l'assistant », interrupteur « En mémoire » par document, catégorie,
  note ; case « Garder en mémoire » cochée par défaut à l'envoi.

### Pistes ensuite (non faites)
- Images et PDF scannés (OCR) : un bulletin photographié n'a pas de texte.
- Choisir, par agent, s'il lit la mémoire.

## Lot 15 — Héberger lbc dans l'espace Coder

### Contexte
Le propriétaire a cloné le dépôt sur son poste et s'est connecté à son serveur
Coder (Unraid) avec la CLI `coder`. Il n'a encore aucun modèle d'espace. Le
clone local ne sert qu'à avoir le code. L'espace Coder, lui, doit **héberger
le site pour des tests**, et le propriétaire doit pouvoir y accéder depuis son
poste.

Aujourd'hui, la démo se lance à la main dans un terminal de l'espace et
s'arrête quand on le ferme. Le site réel (MCP et `arpent-api`) demande deux
processus et une suite de commandes connue seulement de `docs/SITE.md`.

### A. De son côté : commandes CLI (aucun changement dans le dépôt)
1. **Créer le modèle** :
   - `coder templates init lbc-template` : choisir l'exemple Docker qui
     utilise envbuilder (`docker-envbuilder` sur les versions récentes,
     « Docker (Devcontainer) » sur les anciennes) ;
   - puis `cd lbc-template && coder templates push lbc`.
2. **Accès au dépôt privé** : envbuilder clone lui-même le dépôt.
   - Si le serveur Coder n'a pas d'authentification GitHub externe, ajouter
     au modèle `ENVBUILDER_GIT_USERNAME` et `ENVBUILDER_GIT_PASSWORD`, ce
     dernier étant un jeton GitHub à grain fin en lecture seule sur ce seul
     dépôt ;
   - le jeton ne va jamais dans le dépôt.
3. **Créer l'espace** : `coder create lbc --template lbc`, avec le dépôt
   `https://github.com/WardenPro/arpent`.
   - La première construction prend quelques minutes : `post-create.sh`
     installe le venv, `npm ci`, la compilation et Chromium.
   - Suivi : `coder list`, puis `coder ssh lbc`.
4. **Héberger** : `coder ssh lbc -- bash .devcontainer/serve.sh demo` (ou
   `site`). Le site reste en ligne après la déconnexion.
5. **Y accéder depuis son poste** :
   - `coder port-forward lbc --tcp 8010:8010`, puis ouvrir
     http://localhost:8010 (démo : `demo@arpent.test` / `demo password 2026`) ;
   - pour le site réel, utiliser `--tcp 8003:8003` ;
   - les ports du tableau de bord Coder ne marchent qu'avec une URL d'accès
     *wildcard* : la SPA appelle `/api/…` en chemin absolu, ce qu'une
     application montée sous `/@user/lbc/apps/…` casse.
6. **VS Code** (facultatif) : `coder config-ssh`, puis Remote-SSH vers
   `coder.lbc`.

### B. Dans le dépôt : une PR courte
1. **`.devcontainer/serve.sh`**, nouveau, d'environ 80 lignes, en petites
   fonctions bash. Commandes :
   - `demo` : `e2e/server.py --port 8010`. La démo est jetable et repart de
     zéro à chaque lancement ;
   - `site` : lit `.env` s'il existe, lance `arpent-mcp --http` sur 127.0.0.1:8000
     puis `arpent-api` sur 127.0.0.1:8003 :
     - les données vont dans `~/.arpent`, qui pointe vers `.cache/` et
       survit aux reconstructions ;
     - s'il n'y a encore aucun compte, le script rappelle
       `arpent-api create-admin` au lieu de le créer à l'aveugle ;
   - `stop`, `status` et `logs`.
   - Comportement :
     - lancement par `nohup` et `setsid`, avec les PID dans `.cache/run/` et
       les journaux dans `.cache/logs/` ;
     - idempotent : un service déjà en marche n'est pas relancé ;
     - attend `/healthz`, jusqu'à 60 s, avant de dire « prêt ».
   - Tout reste en loopback : le port-forward Coder passe par l'agent, et
     `arpent-mcp` refuse une autre adresse sans jeton (T-MCP du 12a).
2. **`docs/SITE.md`**, section « Environnement de développement » :
   - remplacer les quatre étapes vagues par les commandes CLI de A ;
   - ajouter `serve.sh` et la note sur le *wildcard*.
3. **CI, job `devcontainer`** : ajouter une étape `serve.sh demo` →
   `curl /healthz` sur 8010 → `serve.sh status` → `serve.sh stop`, pour qu'un
   script cassé se voie avant le serveur.
4. **`tests/test_config_files.py`** : ce qui existe déjà suffit. On n'ajoute pas
   de démarrage automatique : `postStartCommand` n'est pas exécuté pareil par
   envbuilder et par VS Code, et un site qui se lance tout seul surprendrait.

### Vérification
- **En local** : `bash -n` et shellcheck (image épinglée par digest, comme
  actionlint) sur `serve.sh`. Ensuite :
  - `serve.sh demo` → `curl 127.0.0.1:8010/healthz`, puis `status` et `stop` ;
  - `serve.sh site` avec un `.env` minimal → `/healthz` sur 8003 et MCP sur
    8000, puis `stop`.
- **Suite complète** : ruff, mypy, bandit, pytest, front, E2E ; puis la PR,
  le job Devcontainer vert, la fusion et le compte rendu en français, avec
  les commandes de A.

## Lot 14 — BrightData depuis le site

### Contexte
Le propriétaire veut saisir les identifiants BrightData depuis le site plutôt
que dans `deploy/.env`. Ses décisions :
- **stockage** : chiffrés sur le serveur, avec une clé maître restée dans
  `.env` ;
- **identifiants** : tous ceux du Web Unlocker, du proxy résidentiel et du
  proxy datacenter, plus le plafond de dépense journalier ;
- **usage** : ils servent au serveur MCP et à l'indexation ; de plus, **l'IA
  du site peut lancer une vraie recherche BrightData pour les comptes
  admin**, sous le plafond journalier. Les autres comptes restent sur les
  outils gratuits.

Deux règles posées au lot 4 changent donc, à la demande du propriétaire :
- les clés ne viennent plus *seulement* de l'environnement ;
- le site peut déclencher une dépense, mais pour un admin seulement et sous
  plafond.

Le modèle de menaces le dit.

### 1. Le coffre : `arpent/brd_secrets.py`
Ce module est hors de `api/`, parce que le serveur MCP et l'indexeur le lisent
aussi.
- **Noms gérés** : `BRD_TOKEN`, `BRD_ZONE`, `BRD_CUSTOMER`,
  `BRD_RESIDENTIAL_ZONE`, `BRD_RESIDENTIAL_PASSWORD`, `BRD_DATACENTER_ZONE`,
  `BRD_DATACENTER_PASSWORD`, `BRD_MAX_USD_PER_DAY`.
- **`get(name, default=None)`** :
  - la variable d'environnement si elle est définie et non vide, sinon la
    valeur du coffre : le `.env` reste prioritaire ;
  - le fichier est relu seulement si son `mtime` change, donc une clé saisie
    sur le site s'applique au MCP sans redémarrage ;
  - c'est l'esprit de `settings.py`, qui relit déjà `os.getenv` à chaque
    appel.
- **Fichier** :
  - `ARPENT_SECRETS_FILE`, par défaut `brightdata.secret` à côté de
    `ARPENT_CACHE_DB`, c'est-à-dire dans `/data` sous compose ;
  - chiffré par Fernet (`cryptography`, déjà dans les verrous, à déclarer dans
    `pyproject`) ;
  - clé dérivée par HKDF-SHA256 de `ARPENT_SECRET_KEY`, une chaîne longue
    (`openssl rand -hex 32`), comme `ARPENT_MCP_TOKEN` ;
  - écrit en atomique (`tmp` puis `os.replace`), mode 0600.
- **Pourquoi chiffrer** : une copie de `/data` ou d'une sauvegarde ne livre
  pas les clés sans le `.env`.
- **Sans `ARPENT_SECRET_KEY`, ou fichier illisible** (mauvaise clé) : le coffre
  est vu comme vide, le statut le dit, et l'écriture est refusée.
- **Remplacer les lectures** `os.getenv("BRD_…")` de ces noms par
  `brd_secrets.get(…)`. Fichiers concernés :
  - `brd.py` (`is_enabled`, `_zone`, `_token`) ;
  - `proxy_client.py` (`ProxyConfig.from_env`) ;
  - `budget.py` (le plafond) ;
  - `adapters/leboncoin.py`, `seloger.py`, `lacentrale.py`, `server.py`,
    `indexer/__main__.py` ;
  - `settings.describe()`, pour que le statut au démarrage voie le coffre.
- **Test de garde** : aucun module hors `brd_secrets.py` ne lit ces noms par
  `os.getenv` ou `os.environ`. Sans lui, un appel oublié lirait l'ancien `.env`
  sans bruit.

### 2. API admin (`routers/admin.py`, schémas, contrat OpenAPI)
- **`GET /api/v1/admin/brightdata`** :
  - pour chaque champ : `set`, `source` (`env`, `site` ou rien) et un indice
    (les 4 derniers caractères d'un secret, la valeur en clair pour une zone,
    l'ID client et le plafond) ;
  - plus `encryption_ready` et `backends`, c'est-à-dire unlocker, résidentiel
    et datacenter prêts ou non ;
  - un secret n'est jamais renvoyé en entier.
- **`PUT /api/v1/admin/brightdata`** :
  - modification partielle : champ absent = inchangé, chaîne vide = effacé ;
  - validation : formats de zone et d'ID client, plafond ≥ 0 ;
  - 400 sans `ARPENT_SECRET_KEY` ;
  - audit `brightdata_updated` avec les seuls *noms* des champs, jamais les
    valeurs.
- **`POST /api/v1/admin/brightdata/test`** `{kind}` :
  - `proxy_client.probe` pour un proxy ;
  - une requête Unlocker vers `geo.brdtest.com` pour le jeton (quelques
    millièmes de dollar, dit sur le bouton) ;
  - réponse `{ok, detail}`, sans identifiant dans le message.
- **Garde-fous** : admin seulement, CSRF comme toute écriture, limiteur
  `ratelimit` sur le test.

### 3. Page admin (front)
- Nouveau panneau « BrightData » dans `/admin`, à côté de l'état du service
  (`ServicePanel.tsx`), qui affiche déjà la dépense du jour.
- **Champs** :
  - secrets en `type=password` ;
  - un champ déjà défini affiche « configuré · …4f2a » ;
  - un champ venu de `.env` est grisé : « défini dans .env, prioritaire ».
- **Boutons** :
  - « Enregistrer » n'envoie que les champs modifiés ;
  - « Effacer » par champ ;
  - « Tester » par backend.
- **Sans clé maître** : un encart donne la ligne à ajouter dans `.env` et la
  commande de redémarrage.
- **Hooks** `useBrightData`, `useSaveBrightData`, `useTestBrightData` dans
  `src/api/admin.ts`, avec le schéma TS régénéré.

### 4. Recherche en direct pour les admins
- **`agents.policy(agent, paid)`** : `allow_paid=paid`. Dans
  `service.answer`, `paid` vaut vrai si la personne est admin **et** qu'un
  backend BrightData est prêt.
  - La liste d'outils d'un agent reste un plafond : un agent sans `search`
    n'y a pas droit.
  - Avec `allow_paid`, `ToolPolicy.arguments` laisse déjà `dossier` scraper.
- **Consigne au modèle** : quand `search` est offert, une ligne s'ajoute à la
  consigne du site (`loop.SYSTEM`). Elle dit :
  - d'essayer d'abord `search_cache` ;
  - que `search` coûte de l'argent ;
  - de le dire à la personne quand il l'utilise.
- **Délai** : `search` et `get_listing` ont un délai d'outil plus long
  (180 s), car l'Unlocker peut prendre 150 s. Les autres outils gardent 60 s.
  Un tour de chat a en plus un budget total de 10 min pour ses outils
  (`turns.CHAT_BUDGET_S`) : au-delà, ils sont refusés et le modèle répond avec
  ce qu'il a ; le tour est coupé à 12 min. Un serveur MCP qui meurt ou
  redémarre pendant un appel est vu en ~10 s (ping), et le pont rouvre une
  session pour la suite (`mcp_bridge.Link`).
- **Les garde-fous restent ceux du MCP** :
  - le plafond `BRD_MAX_USD_PER_DAY`, lu via le coffre, fait refuser les
    backends payants (`BudgetExceeded`) ;
  - les résultats sont indexés dans `listings.db`, puis `present_listings` les
    montre comme d'habitude.
- **Hors périmètre** : le coût BrightData n'entre pas dans le quota mensuel
  LLM de la personne. Le plafond journalier commun suffit, puisque seuls les
  admins y ont accès.

### 5. Déploiement et docs
- **`.env.example`** : `ARPENT_SECRET_KEY` et `ARPENT_SECRETS_FILE`. Le test de
  complétude l'exige.
- **Compose** : rien à ajouter, `api` et `mcp` lisent le même `.env` et le même
  `/data`. L'indexation sur l'hôte lit le fichier sous `deploy/data` avec la
  même clé.
- **`arpent/backup.py`** : le fichier chiffré entre dans la sauvegarde ;
  sans `.env`, il reste illisible.
- **`docs/THREAT_MODEL.md`** :
  - nouvelle ligne T25 « Identifiants BrightData saisis sur le site » :
    admin seulement, CSRF, chiffrement hors du disque de données, jamais
    réaffichés, audit sans valeur, `.env` prioritaire ;
  - T2 mis à jour : recherche payante pour les admins seulement, sous
    plafond.
- **`docs/SITE.md`** (administration), **`docs/EXPLOITATION.md`** (clé
  maître) et **`docs/MCP.md`** (variables) : mis à jour.

### Tests
- **Coffre** :
  - aller-retour chiffré ;
  - `.env` prioritaire ;
  - mauvaise clé = vide, sans exception ;
  - écriture atomique et mode 0600 ;
  - relecture après changement du `mtime` ;
  - test de garde sur les `os.getenv`.
- **API** :
  - 403 pour un membre, 403 sans en-tête CSRF ;
  - 400 sans clé maître ;
  - effacer un champ ;
  - source `env` signalée ;
  - aucune réponse et aucune ligne d'audit ne contient la valeur saisie ;
  - test de connexion avec `probe` simulé ;
  - fuzz schemathesis (les routes entrent dans l'OpenAPI).
- **Politique** :
  - un admin, BrightData prêt : `search` est offert ;
  - un membre : jamais ;
  - un admin sans BrightData : non ;
  - un agent sans `search` : non ;
  - délai long pour `search`.
- **Front** : test du panneau (affichage masqué, champ grisé quand il vient de
  `.env`, seuls les champs modifiés envoyés).
- **E2E** : le serveur de démo définit `ARPENT_SECRET_KEY`. L'admin enregistre un
  jeton, la page affiche « configuré · …abcd », et le jeton n'apparaît nulle
  part dans la page.

### Vérification
- **Contrôles locaux et CI** : ruff, mypy, bandit, pytest, front, E2E et
  contrat OpenAPI régénéré ; CI verte avant fusion.
- **Pile compose locale** :
  - saisir des identifiants factices sur `/admin` ;
  - vérifier que le fichier sur `/data` est chiffré (illisible avec `cat`) ;
  - le statut MCP les voit sans redémarrage ;
  - l'effacement les retire.

Notes de réalisation (14) :
- le coffre accepte n'importe quel nom : un nom qu'il ne gère pas
  (`BRD_MOBILE_ZONE`, `BRD_PROXY_ZONE`, les `…_COUNTRY`) vient simplement de
  l'environnement. Le test de garde a trouvé une dernière lecture directe,
  `os.getenv(f"BRD_{K}_COUNTRY")`, dans `proxy_client.py` ;
- les écritures sont sérialisées par un verrou : deux admins qui
  enregistrent des champs différents en même temps ne perdent rien (l'E2E le
  fait, desktop et mobile sur le même coffre) ;
- un champ vidé à la main veut dire « inchangé » ; effacer une valeur passe
  par le bouton « Effacer », pour qu'un champ vidé par erreur n'efface pas une
  clé ;
- en pratique, la recherche en direct sert à l'assistant sans agent : aucun
  agent fourni n'a `search` dans sa liste, et les agents personnels ne peuvent
  choisir que des outils gratuits ;
- « prêt pour la recherche » = Web Unlocker ou proxy résidentiel : la zone
  datacenter ne sert qu'à `proxy_fetch`, que le site n'offre jamais ;
- le test du Web Unlocker est une requête facturée, comptée dans la dépense
  du jour et refusée au-delà du plafond ; un message d'échec est expurgé de
  tout secret configuré (une URL de proxy peut contenir son mot de passe) ;
- le fichier chiffré entre dans la sauvegarde et la restauration ; sur
  l'hôte, l'indexation le lit si elle a la même clé et le droit de lecture
  (uid 10001, mode 0600), sinon les `BRD_*` du `.env` de l'hôte servent.

## Lot 13 — README vitrine

### Contexte
Le propriétaire veut un README « plus pro, avec des images du produit ». Le
README actuel fait 800 lignes : il est né avec le serveur MCP et a grossi lot
après lot, en mélangeant présentation, outils MCP, variables d'environnement,
base DVF, carte historique et exploitation. Il n'a aucune image. Décisions du
propriétaire :
- README court et visuel ; le détail technique déménage dans `docs/` sans rien perdre ;
- captures prises sur le jeu de démonstration (annonces fictives, photos en
  dégradés : de vraies photos d'annonces ne se publient pas) ;
- en français.

### Captures reproductibles
- Nouveau `frontend/e2e/screenshots/readme.spec.ts`. Il s'appuie sur la même
  pile que l'E2E : `e2e/server.py` (monde de démo, faux modèle qui joue la
  conversation « La Ciotat vue mer », vrai MCP en mémoire).
  - Configuration à part, `frontend/playwright.screenshots.config.ts`, qui
    reprend le `webServer` de `playwright.config.ts`.
  - Le `playwright.config.ts` principal ignore `e2e/screenshots/`, donc la CI
    normale ne la lance pas.
  - Commande : `npm run screenshots`.
- La barre latérale est figée comme dans `visual.spec.ts` : chats, alertes,
  mois et agents personnels.
- Les images vont dans `docs/images/`, en 1440 × 900 (desktop) et 412 × 839
  (mobile), avec `deviceScaleFactor: 1` pour garder des PNG légers.
- Pages capturées :
  1. `chat.png` : la conversation La Ciotat, avec les appels d'outil dépliés, la
     carte « Annonces à La Ciotat » et la vue scindée « Ouvrir à droite ». C'est
     l'image d'en-tête.
  2. `explorer.png` : explorateur trié par décote, puces de filtres et badges
     « x % sous le marché ».
  3. `listing.png` : fiche annonce avec le bloc marché et les ventes DVF.
  4. `map.png` : carte des prix au m² par commune, avec bulles et légende.
  5. `agents.png` : les agents.
  6. `home.png` : l'accueil.
  7. `light.png` : l'explorateur en thème clair.
  8. `mobile.png` : le chat sur téléphone.
- Production par la CI, comme les références visuelles du 12c. Les fonds de
  carte (OpenFreeMap, ESRI) sont injoignables depuis le poste de
  développement, et le runner GitHub rend les polices comme la CI.
  - Workflow manuel `screenshots.yml` (`workflow_dispatch`) : build, puis
    `npm run screenshots`, puis artefact `screenshots`. Il sert au propriétaire
    pour rafraîchir les images plus tard.
  - Pour cette PR : une étape temporaire du job E2E sort les images dans le
    journal (tar + base64). Je les relis, je les committe, puis je retire
    l'étape avant la fusion.
  - Toutes les actions et images sont épinglées par SHA ou digest :
    `test_config_files.py` le vérifie.

### Nouveau README (≈ 150 lignes)
1. **En-tête** : nom et accroche en une phrase (« Trouver les biens sous le
   prix du marché, avec un assistant IA branché sur les données publiques »),
   badges CI et licence s'il y en a une, puis l'image `chat.png`.
2. **Ce que fait le produit** : 5 ou 6 blocs courts, chacun avec sa capture.
   - Assistant et agents.
   - Explorateur et décote.
   - Fiche et marché DVF.
   - Carte.
   - Alertes et documents.
   - Serveur MCP pour Claude Desktop ou Code.
   - Un tableau d'images (2 colonnes) pour clair et mobile.
3. **Démarrer en 2 minutes** :
   - démo locale : `e2e/server.py`, compte de démo ;
   - production : `deploy/` avec compose et Caddy ;
   - MCP seul : `run_mcp.sh` et configuration de Claude.
4. **Architecture** : un schéma (bloc de texte du plan, mis à jour : Caddy →
   arpent-api → MCP, worker, app.db, listings.db, fournisseurs LLM), puis 3
   lignes sur les choix (MCP en HTTP, aucun scraping payant depuis le site,
   clés seulement dans l'environnement).
5. **Qualité et sécurité** : la grille de tests en une liste (CI, E2E,
   visuel, fuzz, mutation, chaos, ZAP, k6), puis les liens vers
   `TESTING.md` et `THREAT_MODEL.md`.
6. **Documentation** : un tableau de liens vers les fichiers de `docs/`.
7. **Avertissement** : un usage personnel, le respect des conditions des sites
   et le coût BrightData, repris des Notes actuelles.

### Déménagement du détail (aucun contenu perdu, texte repris tel quel)
- **`docs/MCP.md`** :
  - Fonctionnalités du MCP : `dossier`, recherche, analyse immobilière,
    automobiles.
  - Architecture du paquet, flux de sous-évaluation, score.
  - Outils MCP exposés.
  - Installation, variables d'environnement, base DVF, configuration MCP.
  - Sources de données, ajout d'un adaptateur.
- **`docs/SITE.md`** : la section « Site web » (pages, commandes `arpent-api`,
  comptes, réinitialisation, fournisseurs).
- **`docs/EXPLOITATION.md`** :
  - Visualisation (`/legacy`, atlas).
  - Indexation de masse.
  - Exploitation, déploiement `deploy/`.
- **Tests** : la section « Tests » du README rejoint `docs/TESTING.md`, s'il
  manque quelque chose.
- **Liens à vérifier** : `grep -rn "README" docs/ deploy/ ops/ arpent/`
  pour corriger les renvois du type « voir le README, section … ».
- **Vérifié** :
  - aucun test ne lit le README ;
  - le `Dockerfile` le copie, car c'est le `readme` du `pyproject` : il doit
    rester à la racine ;
  - `docs/AUDIT.md` et `docs/PLAN-WEB.md` y renvoient, liens à mettre à jour.
- **Pas de licence** dans le dépôt : pas de badge de licence, et pas de
  licence choisie à la place du propriétaire.

### Vérification
- `npm run screenshots` en local : le script passe. La carte s'affiche sur un
  fond uni ici, avec les tuiles en CI.
- Pour chaque image committée, la relire (outil Read) avant le commit. Points
  à vérifier :
  - aucune donnée personnelle : seul le compte de démo `demo@arpent.test` apparaît ;
  - pas d'état parasite.
- Liens relatifs du README et des nouveaux docs vérifiés par un petit script :
  chaque `](chemin)` local existe.
- Suite complète (ruff, mypy, bandit, pytest, front, E2E) et CI verte, puis
  PR, fusion et compte rendu.

Notes de réalisation (13) :
- la configuration de captures lance son propre serveur de démo, neuf, sur le
  port 8011, et rien d'autre ne tourne contre lui. La barre latérale montre
  donc exactement ce que le script a fait, sans rien figer à la main ;
- chaque capture attend que le réseau soit au repos : l'accueil était pris
  avant l'arrivée de ses données ;
- les appels d'outil du chat sont dépliés au dernier moment : la relecture de
  la conversation à la fin du flux les replie ;
- le mobile est rendu en `deviceScaleFactor: 2` plutôt que 2,625 (Pixel 7),
  pour une image moins lourde ;
- les sections déplacées dans `docs/` sont reprises telles quelles, liens
  relatifs corrigés. Un script vérifie chaque lien et chaque ancre. Quelques
  phrases périmées ont été mises à jour : « le site se construit par lots »,
  « CI sur 3.11 et 3.12 », « suite en 1,5 s ».

## Lot 12 — Rétrospective : fiabiliser et sécuriser

### Contexte
Relecture du projet après le lot 11, à la recherche de ce qui casserait ou fuirait
une fois le site en ligne. Une faille est réelle et vient du déploiement du lot 11
(l'IP des visiteurs derrière Caddy). Les autres points sont des manques : rien n'est
cassé aujourd'hui, mais un incident coûterait cher. Trois PR, par ordre de priorité.

### PR 12a — Corriger ce qui est faux (P0)
1. **Tout le monde a la même IP derrière Caddy.** `client_ip()`
   (`arpent/api/auth.py`) lit `request.client.host`, c'est-à-dire l'IP du
   conteneur Caddy. Or le limiteur de connexion bloque dès qu'une de ses clés
   (IP ou e-mail) est saturée (`ratelimit.LOGIN.blocked(*keys)`, `any`). Cinq
   mauvais mots de passe tapés par n'importe qui bloquent donc **toutes** les
   connexions pendant 15 min. Le journal d'audit enregistre aussi une fausse IP.
   - Correctif : `uvicorn.run(..., proxy_headers=True, forwarded_allow_ips=…)` dans
     `api/__main__.py`, réglé par `ARPENT_TRUSTED_PROXIES` (vide par défaut : aucun
     en-tête n'est cru). Compose le règle sur le réseau interne. Caddy envoie déjà
     `X-Forwarded-For`.
   - Tests : un `X-Forwarded-For` est cru seulement s'il vient d'un proxy de
     confiance. `smoke.sh` vérifie que cinq échecs sur une autre adresse n'empêchent
     pas l'admin de smoke de se connecter.
2. **Pas de HSTS.** Ni Caddy ni l'app n'envoient `Strict-Transport-Security`.
   - Ajouter dans `deploy/Caddyfile` : `header Strict-Transport-Security
     "max-age=31536000"` et un `Permissions-Policy` (micro autorisé pour la dictée,
     le reste coupé).
   - L'app ne le pose pas elle-même : en développement, elle tourne en http.
   - `smoke.sh` vérifie l'en-tête.
3. **Le serveur MCP en HTTP n'a aucune authentification.** Tout ce qui atteint
   `mcp:8000` peut appeler `search`, un outil payant, ou `proxy_fetch`. La liste
   blanche n'est appliquée que par l'API.
   - Ajouter un jeton partagé `ARPENT_MCP_TOKEN` : vérifié par un middleware ASGI dans
     `server.py` en mode `--http`, envoyé par `assistant/mcp_bridge.py` dans l'en-tête
     `Authorization`.
   - `arpent-mcp --http` refuse de démarrer sur une adresse autre que loopback sans
     jeton.
   - Compose passe le même jeton aux deux services, lu dans `deploy/.env`.
   - Tests : 401 sans jeton ou avec un mauvais jeton, 200 avec le bon.
4. **Rien ne sauvegarde les données du site.** `ops/backup.sh` ne copie que
   `listings.db`. `app.db` (comptes, conversations, quotas, audit), `documents/`
   et le profil Postgres sont perdus avec le disque.
   - Étendre `ops/backup.sh` : `app.db` par l'API `backup()` de SQLite (même
     vérification `integrity_check` que pour listings), `documents/` en tar,
     `pg_dump` si `ARPENT_APP_DB_URL` est en Postgres. Rotation inchangée.
   - Nouveau `ops/restore.sh`.
   - `deploy.yml` lance une sauvegarde avant `pull`/`up`, pour pouvoir revenir en
     arrière après une migration.
   - Nightly : sauvegarde → restauration dans une pile neuve → `smoke.sh`.

Notes de réalisation (12a) :
- l'en-tête `X-Forwarded-For` est lu par l'app elle-même
  (`ProxyHeadersMiddleware` dans `create_app`, uvicorn sans `proxy_headers`) :
  le comportement est ainsi testé par `TestClient` ;
- compose fixe le sous-réseau de son réseau (`ARPENT_SUBNET`, 172.30.89.0/24 par
  défaut) pour que l'API puisse le nommer ; un visiteur sur l'hôte lui-même
  apparaît comme la passerelle de ce réseau, ce qui est juste ;
- le serveur MCP n'utilise plus `mcp.run` en HTTP : `_serve_http` monte
  l'app streamable-http derrière `BearerAuth` et la sert avec uvicorn ;
- sauvegardes : la logique de `ops/backup.sh` est passée dans
  `arpent/backup.py`, pour être testée et tourner dans l'image, qui n'a
  pas `ops/` ; `arpent-worker` prend la sauvegarde quotidienne quand
  `ARPENT_BACKUP_DIR` est défini (compose : `/data/backups`), sans cron. Le
  `pg_dump` du profil Postgres n'est fait que si l'outil est présent, sinon
  la commande à lancer est donnée ;
- `smoke.sh` attend Caddy jusqu'à une minute : sans healthcheck, il pouvait
  être interrogé avant d'avoir son certificat.

### PR 12b — Durcir (P1)
5. **Conteneurs** (`deploy/compose.yml`, ancre `x-app`) :
   - `read_only: true` et `tmpfs: /tmp` ;
   - `cap_drop: [ALL]` (Caddy garde `NET_BIND_SERVICE`) ;
   - `security_opt: [no-new-privileges:true]` ;
   - plafonds mémoire et CPU ;
   - rotation des logs Docker (`max-size: 10m`, `max-file: 5`) : sans elle, les
     logs JSON finissent par remplir le disque.
   - Vérification : la pile complète et `chaos.sh` passent avec ces réglages.
6. **Chaîne d'approvisionnement** :
   - actions GitHub épinglées par SHA (Dependabot les tient à jour) ;
   - images outils (gitleaks, actionlint, hadolint, ZAP) épinglées par version ;
   - images de base du Dockerfile épinglées par digest ;
   - écosystème `docker` ajouté à `.github/dependabot.yml`.
7. **Comptes** :
   - `POST /api/v1/me/password` (ancien mot de passe exigé, les autres sessions
     sont révoquées) ;
   - liste et révocation de ses propres sessions dans le menu du compte ;
   - réinitialisation par l'admin : un lien à usage unique, sur le modèle des
     invitations (`accounts.create_invite`), sans SMTP obligatoire ;
   - expiration après 7 jours d'inactivité en plus des 30 jours fixes
     (`SESSION_DAYS`, `accounts.resolve_session`).
   - Tests : isolation, CSRF, audit, fuzz (les nouvelles routes entrent dans
     l'OpenAPI).
8. **Limiteur de débit en mémoire.** Il est garanti seulement avec un seul worker
   uvicorn. L'API refuse de démarrer si `WEB_CONCURRENCY` > 1 et le dit, au lieu
   de laisser le limiteur fuir sans bruit. Depuis, un Redis partagé
   (`ARPENT_REDIS_URL`, optionnel) lève ce refus : les limites s'y comptent
   pour tous les processus (docs/EXPLOITATION.md, « Plusieurs processus »).

Notes de réalisation (12b) :
- SHA des actions relevés dans les journaux des runs de ce dépôt (« Download
  action repository … (SHA:…) ») plutôt que recopiés d'ailleurs ; les
  actions tierces jamais exécutées ici (docker/*, trivy, sbom, k6) sont
  remplacées par la CLI Docker et des images épinglées par digest ; le
  benchmark nightly garde son historique dans un artefact au lieu du cache ;
- `tests/test_config_files.py` vérifie que toute action est épinglée par SHA
  et toute image par digest (il a trouvé l'image `docker/dockerfile:1` de la
  ligne `# syntax=`) ;
- trivy sur l'image actuelle : failles HIGH corrigeables d'openssl et zstd
  dans la base Debian, qui auraient bloqué la prochaine release ; l'étape
  d'exécution applique donc les correctifs Debian au build, en échouant si
  le miroir est injoignable ; trivy tourne aussi dans le job `docker` de la CI ;
- le cache du proxy d'images passe dans `/data/cache/img`, seul endroit
  inscriptible avec la racine en lecture seule ;
- l'identifiant d'une session montré à son propriétaire est l'empreinte de
  l'empreinte stockée : jamais la clé d'une ligne de la base ;
- lien de réinitialisation dans une table à part (`password_resets`,
  migration 0007), valable 24 h ; `arpent-api reset-link` pour l'admin qui a
  perdu le sien ; page `/compte` (mot de passe, sessions) et
  `/reinitialiser/:token`.

### PR 12c — Fiabilité des tests (P1)
9. **Régressions visuelles.** Les références n'ont jamais été committées :
   `toHaveScreenshot` ne compare donc rien.
   - Récupérer l'artefact `visual-baselines` du dernier run de `main` par
     `gh api …/actions/artifacts` et les committer.
   - Si l'hôte de stockage reste bloqué depuis ce poste, demander au propriétaire
     de les committer.
   - Ensuite, `--update-snapshots=missing` → `none` en CI : une image manquante
     fait échouer le run.
10. **Mutation de `borrowing.py`.** 112 mutants survivants : écrire les tests qui
    les tuent, puis remonter le plancher de 68 % à 85 %.
11. **Chaos « LLM lent ».** Un faux fournisseur qui ne répond pas :
    - le délai est appliqué ;
    - l'erreur est dite proprement ;
    - le tour n'est pas compté dans le quota.

    Test pytest, plus une étape de `chaos.sh`.

Notes de réalisation (12c) :
- mutation : les réponses de `borrowing_capacity` et `rent_capacity` sont
  vérifiées mot pour mot (montants, hypothèses, avertissements, refus), et
  chaque borne des deux côtés ; 368 mutants tués sur 375 ; les 7 restants
  sont équivalents (`paid_down > 0` et `r > 0` disent la même chose dans
  `annuity_factor`, `max(1.0, …)` arrondi à zéro de toute façon, etc.) ; le
  plancher passe à 95 % plutôt que 85 %, avec la marge d'une montée de
  version de mutmut qui ajouterait des opérateurs ;
- LLM lent : un vrai fournisseur compatible OpenAI contre un socket qui
  accepte la connexion et ne répond jamais, plutôt que toxiproxy (une image
  de plus à épingler pour un seul cas) ; le message dit désormais « le
  modèle n'a pas répondu à temps (délai de N s dépassé) » au lieu de
  « fournisseur injoignable », qui envoyait chercher du côté du réseau ;
  `chaos.sh` lance le socket muet avec l'image de la pile (`arpent-silent`) et
  utilise le fournisseur `silent` de la config de smoke ;
- références visuelles : l'hôte des artefacts restant bloqué depuis le poste
  de développement, le run de la PR les a écrites dans son journal (étape
  temporaire, retirée avant la fusion) ; elles sont committées et la CI passe
  en `--update-snapshots=none`.
- en relisant la première série d'images : la barre latérale montrait les
  chats et les notifications créés par les autres scénarios en parallèle, qui
  auraient fait échouer la comparaison au hasard ; `visual.spec.ts` fige
  désormais tout ce qui appartient à l'utilisateur de démo (chats, alertes,
  mois, agents personnels), pas seulement les favoris.

### À décider par le propriétaire (non inclus)
- **Alertes.** `/metrics` existe, mais personne n'est prévenu d'une panne. Proposition :
  un profil compose `monitoring` (Prometheus + règles : 5xx, MCP en panne, budget
  BrightData à 80 %, disque) qui notifie par ntfy ou par e-mail. Il faut choisir le
  canal et l'hébergement.
- **2FA (TOTP)** pour les comptes admin.
- **Contrôle « Docker image + compose smoke » rendu obligatoire** dans la protection
  de `main` (un réglage du dépôt que je ne modifie pas).
- **Sauvegarde hors site** (chiffrée, ailleurs que sur le disque du serveur) : il
  faut choisir la destination.

### Vérification
- Chaque PR : ruff, mypy, bandit, pytest + couverture, front, E2E, puis CI verte
  avant fusion (workflow du CLAUDE.md).
- 12a, en local sur la pile compose :
  - cinq échecs de connexion depuis une autre adresse → l'admin se connecte toujours ;
  - `curl -I` montre HSTS ;
  - MCP appelé sans jeton depuis le réseau compose → 401 ;
  - `backup.sh` puis `restore.sh` dans un dossier neuf → `smoke.sh` passe.
- 12b : la pile durcie passe `smoke.sh` et `chaos.sh` ; `docker inspect` montre les
  capacités retirées et le système de fichiers en lecture seule.
- 12c : un changement visuel volontaire fait échouer `visual.spec.ts` ; le score
  mutmut est au-dessus du nouveau plancher.

Points ouverts hérités du lot 0 :
- ~~Premier passage de la CI sur GitHub~~ : fait avec la PR #6 (CodeQL sans
  envoi des résultats : dépôt privé sans code scanning).
- ~~Tests sensibles aux variables `BRD_*` ambiantes~~ : corrigé au lot 1
  (`tests/conftest.py` les retire avant tout import).
- ~~Seuils de couverture~~ : fixés au lot 1 (60 % global, 90 % api/tools, 80 % front).
- Lot 1 : le paramètre de cercle est un `near="lat,lng"` unique (et non
  `near_lat`/`near_lng` côté HTTP) — le fuzzer a montré qu'une paire dépendante
  n'est pas exprimable dans le schéma. L'outil MCP garde `near_lat`/`near_lng`.
- Lot 2 :
  - favoris et vues récentes en `localStorage` en attendant les comptes (lot 3,
    qui les migrera côté serveur) ;
  - « Sauvegarder » (recherche) désactivé jusqu'au lot 3 ;
  - la barre de recherche passe par un parseur à règles
    (`tools/query_parse.py`, `/api/v1/listings/parse`), sans LLM : réponse
    instantanée et hors ligne ; le langage libre ira à l'assistant (lot 4) ;
  - voix : Web Speech API seule (pas de repli Whisper avant les fournisseurs du lot 4) ;
  - captures visuelles de référence produites par la CI (artefact
    `visual-baselines`) et à committer après le premier run ;
  - TypeScript épinglé en 5.9 : `openapi-typescript` 7 ne déclare pas encore TS 6 ;
  - orange des captures conservé pour les aplats sans texte ; `#c94a18` pour
    les boutons à texte blanc (contraste AA).
- Lot 3 :
  - favoris et vues récentes passés côté serveur (`/api/v1/me/*`) ; le
    `localStorage` du lot 2 n'est pas migré (rien d'important n'y était gardé) ;
  - un favori garde un instantané de l'annonce (titre, prix, photo) : la barre
    latérale s'affiche sans relire la base d'annonces, et un favori survit à
    une annonce purgée ;
  - accès fermé par défaut : sans session, toute route `/api/`, `/legacy` et
    `/static/` répond 401, et la SPA affiche la connexion ;
  - limitation de débit en mémoire, par processus : suffisante avec un seul
    worker uvicorn ; à déplacer dans `app.db` si l'API passe à plusieurs ;
  - base applicative migrée à la première connexion (Alembic), SQLite par
    défaut, Postgres testé en CI (job `integration`).
- Lot 4 :
  - le chat est servi en SSE par `POST /api/v1/chats/{id}/messages` ; chaque
    étape est écrite en base au fil de l'eau (`chats`, `chat_messages`,
    `tool_calls`, `usage`) ;
  - le site ne peut jamais autoriser un outil payant (`search`, `get_listing`)
    (depuis le lot 14, les comptes admin y ont droit) : l'option existe dans le
    pont MCP pour les agents du lot 7, sous quota ;
  - les UI tools (`present_listings`) sont exécutés par l'API, pas par le MCP ;
    les id d'annonces sont vérifiés dans le cache ;
  - taux d'emprunt par défaut indicatifs, surchargés par `ARPENT_RATES` ; le
    calcul suit la règle HCSF (35 % assurance comprise, 25 ans) ;
  - un MCP injoignable n'empêche pas de répondre : l'assistant dit qu'il ne
    peut pas chercher ;
  - quota mensuel, renommage automatique des chats par le modèle et faux LLM
    piloté en E2E arrivent aux lots 5 et 10.
- Lot 5 :
  - le chat lit le flux SSE par `fetch` (un `EventSource` ne peut ni POSTer ni
    envoyer l'en-tête CSRF) ; à la fin du flux, la conversation est relue
    depuis le serveur, qui a tout enregistré au fil de l'eau ;
  - la vue scindée montre la sélection de l'assistant (`/api/v1/listings/cards`)
    et renvoie à l'explorateur pré-filtré pour « Voir toutes les annonces » ;
  - le séparateur est déplaçable à la souris et au clavier (flèches) ;
  - restent pour plus tard : partage en lecture seule, renommage automatique
    par le modèle (le titre est la première question), pièce jointe `+` (lot 8) ;
  - captures visuelles : l'artefact `visual-baselines` de la CI n'a pas pu être
    rapatrié depuis l'environnement de développement (hôte de stockage
    bloqué) — à committer depuis un poste qui y a accès.
- Lot 6 :
  - les contours communaux (Admin Express) ne sont pas encore ingérés : une
    commune est dessinée par les mailles H3 rés. 8 où elle a des ventes, toutes
    peintes à la valeur de la commune — même grille que `/legacy`, vérifiée
    par un *tap compare* ; l'ingestion des contours ira avec le déploiement
    (lot 11) ;
  - le €/m² d'une commune est la moyenne de ses médianes de mailles pondérée
    par le nombre de ventes (`value_kind` le dit) ; à partir du zoom 13, chaque
    maille reprend sa propre médiane (« bascule H3 au fort zoom ») ;
  - la barre « Décrivez le bien » passe par le parseur à règles du lot 2 (et
    non par le LLM) : instantané, hors ligne, gratuit ; la commune reconnue
    centre la carte (`/api/v1/map/place`), les autres filtres suivent dans le
    lien « Voir les N annonces » du panneau de commune ;
  - bulles orange = annonces actives par commune (marché choisi), en éléments
    DOM accessibles, 150 au plus ;
  - fonds Plan (OpenFreeMap), Satellite (ESRI) et 3D (bâtiments extrudés
    OpenFreeMap) ; si le fond est injoignable, un fond uni le remplace et les
    prix s'affichent quand même ;
  - zone plus large que 3° : la légende demande de zoomer plutôt que de tracer
    des milliers de mailles ;
  - ensoleillement (6b) reporté : optionnel, sans demande de l'utilisateur ;
  - MapLibre 6 charge son worker à côté de son propre fichier, ce qu'un
    bundler ne voit pas : sans `src/lib/maplibre.ts` (worker empaqueté par
    Vite, `setWorkerUrl`) et `worker-src 'self'` dans la CSP, aucune couche
    GeoJSON ni tuile vectorielle ne s'affichait. L'E2E vérifie désormais que
    des mailles sont réellement rendues.
- Lot 7 :
  - huit agents fournis (`assistant/agents.py`), chacun bâti sur une fiche de
    `playbook.py` ; synchronisés en base au premier usage (mis à jour sur
    place par leur `slug`), en lecture seule ; leur texte et leurs outils sont
    figés par un instantané de contrat (`tests/contracts/agents.json`) ;
  - la liste d'outils d'un agent est un plafond appliqué par le serveur
    (`ToolPolicy.allowlist`) : elle restreint ce que le site autorise déjà et
    ne peut jamais rouvrir un outil payant ou dangereux ; les outils
    d'interface (`present_listings`) restent toujours disponibles ;
  - les instructions d'un agent s'ajoutent aux règles du site, après elles,
    sans pouvoir les lever ;
  - agents personnels : 50 au plus par personne, invisibles des autres (404),
    modèle par défaut au choix ; supprimer un agent garde ses conversations ;
  - `/chat?agent=…` démarre une conversation avec un agent ; la liste des
    outils proposables est `GET /api/v1/assistant/tools` (sous `/agents`, le
    mot « tools » entrait en collision avec `/agents/{id}`, vu par le fuzz) ;
  - « tester » un agent = démarrer une conversation avec lui ; pas d'écran de
    test séparé.
- Lot 8 :
  - un PDF de 10 Mo au plus, 100 par personne ; le type est lu dans les octets
    (`%PDF-` en tête) et les polyglottes (HTML, archive ZIP collée derrière)
    sont refusés ; un envoi trop gros est coupé avant d'être lu en entier
    (`api/upload_limit.py`) ;
  - le texte est extrait par pypdf dans un processus enfant plafonné en
    mémoire, en CPU et en durée (`documents/extract.py`) ; un PDF scanné, protégé
    ou illisible est gardé, avec la raison, mais l'assistant ne peut pas le lire
    (pas d'OCR) ;
  - fichiers hors webroot, un dossier par personne (`ARPENT_DOCUMENTS_DIR`), sous
    un nom choisi par le serveur ; le texte vit en base, c'est lui que lit
    l'assistant ; un document se récupère en téléchargement seulement ;
  - le « + » du composeur joint jusqu'à trois documents par message (ou en envoie
    un nouveau) ; « Analyser » sur la page Documents ouvre une conversation avec
    le document joint (`/chat?document=…`) ;
  - le texte arrive au modèle encadré comme donnée ; seule la première partie
    (6 000 caractères) est dans le message, la suite se lit avec
    `read_document`, un outil du site limité aux documents joints à la
    conversation (et, depuis le lot 16, cherchée avec `grep_documents`) ;
    un document supprimé est dit supprimé au tour suivant ;
  - les fichiers d'un compte supprimé sont effacés avec lui (lot 10).
- Lot 9 :
  - `arpent-worker` est une simple boucle (`ARPENT_WORKER_INTERVAL`, 900 s par
    défaut ; `--once` pour cron et les tests) plutôt qu'APScheduler : un seul
    travail, une période fixe, une passe trop longue décale simplement la
    suivante ;
  - le worker ne scrape jamais (depuis, la veille IA d'un admin le fait, voir
    [SITE.md](SITE.md#brightdata-depuis-le-site)) : il relit `listings.db`
    (annonces vues pour la première fois, vue `price_cuts`) avec les filtres de la recherche
    sauvegardée, par la même requête que `search_cache` ;
  - chaque recherche garde un filigrane (`checked_at`) ; une passe lit la
    fenêtre `]checked_at, maintenant − 120 s]` pour laisser l'indexeur finir
    d'écrire ; 50 événements au plus par passe, le filigrane n'avance que
    jusqu'au dernier lu ; une lecture qui échoue le laisse en place, et la
    passe suivante rattrape ;
  - une contrainte d'unicité (personne, type, annonce, instant) rend les
    passes idempotentes : deux recherches qui trouvent la même annonce ne
    font qu'une notification ;
  - une alerte part de l'instant où on l'active : pas de rattrapage de tout
    l'historique ;
  - e-mail facultatif (`ARPENT_SMTP_*`) : un récapitulatif par personne et par
    passe, des seules notifications fraîches et non lues des recherches qui
    l'ont demandé ; un envoi raté est retenté à la passe suivante ;
  - badge de la barre latérale relu chaque minute ; page Notifications (lu /
    non lu, « Tout marquer comme lu ») avec les interrupteurs de chaque
    recherche ;
  - corrigé au passage : la bulle de la question pouvait s'afficher deux fois
    entre la fin du flux et la relecture de la conversation ; et, sur une
    nouvelle conversation, la réponse pouvait disparaître (la relecture finale
    réutilisait une lecture partie avant que la réponse soit enregistrée) ;
  - corrigé au passage : `POST /auth/register` répond 404 (invitation
    inconnue ou expirée), 403 (réservée à une autre adresse) ou 409 (adresse
    déjà prise) au lieu de 400 ; le fuzz voyait, au hasard, une requête
    valide refusée en 400.
- Lot 10 :
  - quota mensuel mesuré deux fois : coût estimé (prix par modèle de
    `providers.yaml`) et tokens, car un modèle auto-hébergé ne coûte rien ;
    défauts du site `ARPENT_QUOTA_USD` (5) et `ARPENT_QUOTA_TOKENS` (2 M), réglables
    par personne par l'admin (vide = défaut, 0 = pas de limite) ; la jauge
    montre la mesure la plus remplie ;
  - mois civil en UTC : tout le monde repart à zéro au même instant ;
  - blocage doux : un nouveau message est refusé (429, avec la date de
    remise à zéro) à 100 %, une réponse en cours n'est jamais coupée ;
  - admin (`/admin`, admins seulement) : comptes (admin, désactivé, quota,
    suppression), invitations en attente (révocation), état du service
    (fournisseurs avec « tester la connexion », MCP, bases, dépense
    BrightData du jour) ; un admin ne peut ni se désactiver, ni se retirer
    le rôle, ni supprimer son propre compte ;
  - « tester la connexion » envoie un vrai message de quelques tokens au
    modèle, sans outil ; il n'est compté dans le mois de personne ;
  - supprimer un compte efface ses données (cascade en base, plus usage et
    appels d'outils qui n'ont pas de clé étrangère) puis ses fichiers PDF et
    son dossier ; le journal d'audit reste (T14) ;
  - Accueil : une question part directement à l'assistant ; conversations,
    nouveautés des alertes, recherches et agents ;
  - Tarifs : page statique (rien à payer) avec le mois de la personne ;
  - corrigé au passage : une fenêtre modale débordait d'un écran de
    téléphone (412 px) et son bouton « Fermer » n'était plus atteignable ;
    la table des comptes est faite pour tenir sur un téléphone (une page plus
    large que l'écran le fait dézoomer), et l'E2E le vérifie ;
  - corrigé au passage : l'E2E `accounts.spec.ts` naviguait parfois avant que
    la déconnexion soit faite.
- Lot 11 :
  - une seule image pour les trois processus (`deploy/Dockerfile` : Node au
    build seulement, dépendances épinglées par `deploy/requirements.lock`,
    utilisateur non root, extensions DuckDB installées au build) plutôt
    qu'une image MCP séparée : même code, même version, une seule chose à
    scanner et à publier ;
  - `deploy/compose.yml` : api, mcp, worker, Caddy (TLS automatique) ;
    profils `postgres` et `ollama` ; les données restent sur l'hôte, et
    l'indexation et le rafraîchissement des prix restent hors des
    conteneurs (`ops/`) ;
  - `/metrics` Prometheus désactivé par défaut, activé dans compose et
    refusé par Caddy depuis l'extérieur (T18) ; logs JSON par défaut dans
    l'image ;
  - `deploy/smoke.sh` (job `docker` de la CI, non requis, et après chaque
    déploiement) et `deploy/chaos.sh` (nightly : MCP coupé puis relancé) ;
  - nightly : mutation de `borrowing.py` (70 % de mutants tués, plancher
    68 %), fuzz long, tendance des benchmarks, k6 charge et endurance, ZAP,
    Lighthouse ;
  - release sur tag `v*` : trivy avant publication, GHCR, SBOM ; staging
    puis production par `deploy.yml` (SSH), inactifs tant que les
    environnements GitHub ne sont pas configurés : l'hôte, la clé et les
    URL sont au propriétaire ;
  - `.env.example` complété (toute variable lue par le code, testé) ;
  - restent optionnels, sans demande : feature flags (à créer avec la
    première fonctionnalité qui en a besoin), OpenTelemetry, Sentry,
    `/api/v1/rum`, toxiproxy (LLM lent), Stryker, évals LLM et *shadowing*
    (une clé de fournisseur en secret), contours communaux Admin Express
    (lot 6), ensoleillement (6b).

## Contexte

Le projet s'est construit autour du serveur MCP (`arpent/server.py`, 27 outils, FastMCP,
transports stdio / SSE / streamable-http) et d'une carte web en lecture seule
(`arpent/web/`, Starlette + MapLibre en JS sans build). L'objectif devient un **site
complet** qui reproduit les captures fournies : barre latérale, explorateur d'annonces, carte
choroplèthe, et surtout un **chat assistant** qui appelle le MCP avec une IA que l'utilisateur
héberge lui-même ou fournit par clé API. Le tout doit être couvert par une **batterie de tests
en CI GitHub** qui suit la grille de la capture « Pre-production / Testing in production ».

Décisions prises avec l'utilisateur :
- **Public** : moi + quelques proches. Comptes simples sur invitation, quota mensuel par
  personne, pas de paiement. « Tarifs » reste une page statique.
- **IA** : configuration des fournisseurs **à la façon d'opencode** (fichier `providers` avec
  `baseURL`, `apiKey` et liste de modèles). Trois types d'adaptateur : *compatible OpenAI*
  (Ollama, vLLM, LM Studio, OpenRouter, opencode zen, Mistral, Groq…), *Anthropic* et *OpenAI*.
- **Front** : React + Vite + TypeScript, compilé en statique et servi par le backend Python.
  Un seul déploiement, pas de Node en production.
- **Modules** : Accueil, Annonces, Carte, Chat, Agents, Favoris, Recherches, Vues récemment,
  **Documents** et **Notifications/alertes**. Hors périmètre : déposer des annonces, paiement.

Ce qui existe et sera réutilisé, sans le réécrire :
- La notation « x % sous le marché » et la médiane locale : `detect/immo.py`,
  `web/ranking.py:39 score_batch`, `market.py`, `scoring.py`, `hedonic.py`.
- La grille H3 des ventes DVF (`dvf_h3`), `web/data.py` (`mesh`, `listings`, `filter_sql`,
  `cell`) et la connexion DuckDB unique qui attache SQLite (`duck.py:32`).
- Les sources `dossier.py`, `opendata.py`, `geo.py`, `yields.py` et le routage `playbook.py`.
- Le contrôle des URL `url_safety.py` et `store.py` (migrations via `PRAGMA user_version`).

Contraintes à respecter :
- Le site **ne déclenche aucun scraping payant** sans action explicite.
- Ne jamais supprimer `run_mcp.sh`.
- `ruff check .` reste propre et la suite actuelle (~460 tests) reste verte.
- Fonctions de moins de 50 lignes, petits fichiers, commentaires qui expliquent le *pourquoi*.

---

## Architecture cible

```
navigateur (React SPA)
   │  HTTPS, cookie de session, SSE pour le chat
   ▼
arpent-api (FastAPI) ── app.db (SQLAlchemy+Alembic, SQLite par défaut, Postgres supporté)
   │   ├── /api/v1/listings, /map…  → web/data.py + ranking.py (lecture DuckDB/SQLite)
   │   ├── /api/v1/chats…           → assistant/ (boucle LLM)
   │   │        ├── providers/  openai_compat · anthropic · openai   ← providers.yaml
   │   │        └── mcp_bridge  ── streamable-http ──► arpent-mcp (server.py --http)
   │   └── sert frontend/dist en statique
arpent-worker (alertes) ── lit listings.db + price_cuts, écrit les notifications dans app.db
```

**Pourquoi FastAPI** (alors que `PLAN-VISUALISATION.md` avait retenu Starlette pur) : le site
complet a besoin d'un **schéma OpenAPI**. Il sert à générer le client TypeScript et à faire les
tests de contrat et de fuzz (schemathesis). FastAPI est construit sur Starlette, donc
`web/app.py` se monte tel quel sous `/legacy` pendant la transition.

**Pourquoi le chat passe par le MCP en HTTP, et non par des appels Python directs** : on garde
exactement le contrat qu'utilisent Claude Desktop et opencode. Le MCP devient un service à part
entière, et les tests utilisent le transport mémoire du SDK
(`mcp.shared.memory.create_connected_server_and_client_session`).

Nouvelle arborescence :

```
arpent/api/          FastAPI : main.py, deps.py, routers/{auth,listings,map,chats,agents,
                          documents,notifications,me,admin,health,img}.py
arpent/appdb/        models.py, session.py, alembic/
arpent/assistant/    config.py (providers.yaml), providers/{base,openai_compat,anthropic}.py,
                          mcp_bridge.py, loop.py, ui_tools.py, prompts/, agents_seed.py
arpent/worker/       alerts.py, __main__.py
arpent/tools/        nouveaux outils MCP (borrowing.py, cache_search.py) enregistrés dans server.py
frontend/                 Vite + React + TS + Tailwind, src/{app,components/ui,features/*,api}
e2e/                      Playwright (acceptance, visuel, axe)
perf/                     scénarios k6 (load, soak)
deploy/                   Dockerfile (multi-stage node→python), compose.yml, Caddyfile,
                          providers.example.yaml
docs/TESTING.md, docs/THREAT_MODEL.md
```

Bibliothèques front : react-router, TanStack Query, Tailwind v4, Radix (primitives
accessibles), lucide-react, maplibre-gl, react-resizable-panels (vue scindée), react-markdown.
Le client API est généré par `openapi-typescript`.

Thème sombre par défaut avec bascule clair (icône lune). Jetons de couleur relevés sur les
captures :

| Rôle | Couleur |
|---|---|
| fond | `#141414` |
| panneaux | `#1b1b1b` |
| bordures | `#2a2a2a` |
| accent orange | `#F0612D` |
| vert « sous le marché » | `#22c55e` |

Police Inter.

---

## Découpage en lots (chacun = une PR intégrable seule, avec ses tests)

### Lot 0 — Fondations et CI de base
- Squelette `frontend/` (Vite React TS, Tailwind, ESLint, Prettier, Vitest).
- Squelette `arpent/api/` FastAPI, avec `/healthz`, `/readyz` et `web.app` monté sous
  `/legacy`.
- `pyproject` : nouvelles dépendances (fastapi, sqlalchemy, alembic, argon2-cffi, sse-starlette,
  pyyaml, pypdf). Le groupe `dev` ajoute hypothesis, pytest-cov, schemathesis, mypy,
  pytest-benchmark, bandit, pip-audit.
- Lockfiles : `uv.lock` ou `requirements-lock.txt`, et `package-lock.json`. Cela comble la
  lacune signalée par `docs/AUDIT.md`.
- La CI est éclatée en jobs parallèles (cf. section CI). Le contrôle du wheel inclut
  `frontend/dist`.
- `docs/TESTING.md` donne la grille des tests (section plus bas) et `docs/THREAT_MODEL.md` la
  v1.

### Lot 1 — API annonces v1 + photos
- **Migration store v5** : colonne `images` (JSON). `Listing.images` existe déjà dans
  `schemas.py:39` mais n'est pas persisté. `upsert_listings` (`store.py:428`) l'écrit. Les
  anciennes lignes s'affichent avec un visuel de remplacement.
- **Outil de recherche gratuite dans la base** `arpent/tools/cache_search.py`.
  - Paramètres :
    - filtres (kind, type, prix, surface, pièces, DPE, ville/CP/dépt, rayon)
    - **mots-clés plein texte** sur titre et description (« vue mer »)
    - vendeur particulier ou pro
    - tri : récentes, pertinence, prix, €/m², décote
    - pagination
  - Retour : les annonces + la position marché par lot via `ranking.score_batch`.
  - Il est exposé à la fois comme **outil MCP `search_cache`** et derrière
    `GET /api/v1/listings`. On réutilise `web/data.filter_sql` en l'étendant.
- `GET /api/v1/listings/{id}` : fiche + dossier, en réutilisant `web/data` / `dossier.py`.
- `GET /api/v1/img?u=` : proxy d'images avec liste blanche d'hôtes (CDN leboncoin, seloger)
  via `url_safety.py`. Il évite le hotlink et garde une CSP stricte. Cache disque borné.
- Tests :
  - unitaires et fonctionnels
  - hypothesis sur `filter_sql` et le parseur de mots-clés
  - schemathesis sur l'OpenAPI
  - benchmark de `search_cache` sur un fixture de 20 k lignes
  - test SSRF du proxy d'images (IP privées, redirections, schémas)

### Lot 2 — Coque du site + explorateur d'annonces (captures 3 et 5, panneau droit)
- **Barre latérale** (capture 7), repliable avec la flèche.
  - Logo, recherche, thème, bouton replier.
  - **Explorer** : Accueil, Documents, Annonces, Carte, Agents.
  - **Chats récents**, 5 visibles + « Voir les N autres ».
  - **Favoris** (« Tout voir »), **Recherches** (« Tout voir »).
  - **Vues récemment** avec vignette, prix et titre, plus « Effacer ».
  - **Vos annonces** réduit à Notifications avec badge.
  - **Vos agents**, 3 visibles + « Voir les N autres ».
  - **Tarifs**, puis jauge **Votre mois xx %**.
- **Page « Explorer les annonces »** :
  - barre de recherche (ville, type, mot-clé) avec bouton micro orange
  - puces de filtres retirables et « Tout effacer »
  - **Filtres** (avec compteur) en tiroir
  - compteur « N biens », **Sauvegarder** (recherche), **Nouvelle recherche**
  - bascule **Vente / Location**
  - tri : Plus récentes, Pertinence, Prix ↑↓, €/m², Décote
  - bascule **Liste / Carte**
- **Carte annonce** :
  - mosaïque 1 grande photo + 3 petites, badge « +N »
  - badge **DPE** coloré, cœur favori
  - prix et **€/m²**
  - « Appartement, 4 pièces, 76 m² », « Ville (CP) »
  - badges verts « Opportunité, 28 % sous le marché », « Nouvelle annonce »
  - extrait de description sur 2 ou 3 lignes
  - Particulier / Professionnel
  - Location affiche « 1 400 € /mois »
- Défilement infini, squelettes de chargement, états vide et erreur, responsive.
- **Fiche annonce** `/annonces/:id` : galerie, caractéristiques, bloc marché (médiane locale,
  décote, comparables DVF), risques, DPE, lien vers l'annonce source. Elle reprend le contenu
  de `dossier.js`.
- **Voix** : Web Speech API (fr-FR). Repli optionnel sur `/audio/transcriptions` d'un
  fournisseur compatible OpenAI (Whisper).
- Tests :
  - composants (Vitest + Testing Library) : carte, puces, tri
  - E2E Playwright : filtrer, trier, basculer liste/carte
  - captures visuelles de référence
  - axe a11y

### Lot 3 — Comptes et données personnelles
- Inscription **sur invitation** (lien créé par l'admin) ; mot de passe argon2.
- Session en cookie httpOnly, Secure, SameSite=Lax, plus un en-tête anti-CSRF.
- Limitation de débit sur login et chat. Premier admin créé par `arpent-api create-admin`.
- Tables :
  - `users`, `sessions`, `invites`
  - `favorites`, `saved_searches` (filtres JSON)
  - `recent_views`
  - `audit_log` (connexions, appels d'outils, usage des clés)
- Endpoints `/api/v1/me/*` (favoris, recherches, vues) et branchement de la barre latérale.
- Tests :
  - authentification et autorisation : un utilisateur ne lit jamais les données d'un autre
  - migrations Alembic aller et retour, sur SQLite **et** Postgres
  - CSRF, limitation de débit

### Lot 4 — Passerelle IA + pont MCP + nouveaux outils
- **`providers.yaml`**, sur le modèle d'opencode :
  ```yaml
  providers:
    ollama:    {type: openai-compatible, baseURL: http://ollama:11434/v1, apiKey: "{env:OLLAMA_KEY}",
                models: {qwen3-32b: {label: "Rapide", tools: true, context: 32768}}}
    anthropic: {type: anthropic, apiKey: "{env:ANTHROPIC_API_KEY}", models: {…: {label: "Approfondi"}}}
    openai:    {type: openai, apiKey: "{env:OPENAI_API_KEY}", models: {…}}
  default_model: ollama/qwen3-32b
  ```
  - Les clés sont lues uniquement depuis l'environnement ; jamais en base, jamais renvoyées
    au front.
  - Validation pydantic au démarrage, rapport du type `settings.load()`.
  - Le sélecteur « Rapide » de la capture liste les `label`.
- **Adaptateurs**, derrière une interface commune `stream(messages, tools) → events` :
  - `openai_compat` : chat/completions + tools, streaming
  - `anthropic` : messages + tool_use
  - Le format d'outil MCP (JSON Schema) est converti vers chacun.
- **`mcp_bridge.py`** : `ClientSession` en streamable-http vers `arpent-mcp`.
  - Il fait `list_tools` en cache et applique une **liste blanche par agent**.
  - Exclus par défaut : `proxy_fetch`, `proxy_probe`, `shutdown_browser`, `scrape_backends`.
  - Le `search` en direct, qui est payant, ne passe que si l'agent l'autorise **et** dans la
    limite du quota du jour. Sinon le modèle doit utiliser `search_cache`.
- **`loop.py`** : boucle outil → modèle avec un maximum de N tours, timeout par outil, et
  résultats d'outil tronqués ou résumés pour tenir dans le contexte.
  - Le texte des annonces est traité comme des **données** : il est encadré et l'instruction
    système le précise. C'est la défense contre l'injection de prompt via les descriptions.
- **Outils d'interface** (rendus par le front, non envoyés au MCP) :
  - `present_listings(title, subtitle, listing_ids, filters, total)` affiche la carte
    « Annonces à Paris — La plus proche de votre demande » : un paquet de cartes empilées, la
    meilleure dessus (décote, puis adéquation : l'ordre du modèle), les suivantes par flèches,
    ← →, glissé ou défilement horizontal ; « Voir les N annonces », « Ouvrir à droite ».
    Un modèle qui cite des annonces par lien sans l'appeler reçoit la carte quand même
    (`ui_tools.auto_block`, en fin de tour), avec les annonces montrées par les spécialistes.
  - `present_budget(...)` affiche l'encart de budget.
  - `compare_listings(listing_ids)` met deux à quatre annonces du cache côte à côte, ventes
    entre elles ou locations entre elles : le tableau de `/favoris/comparer` dans la réponse,
    et un résumé chiffré des écarts pour le modèle (`assistant/comparison.py`). Un tableau par
    réponse ; rien n'est scrapé.
  - Le backend vérifie que les `listing_ids` existent.
- **Nouveaux outils MCP** :
  - `borrowing_capacity` (`tools/borrowing.py`) :
    - Entrées : salaire **brut ou net**, statut (cadre / non-cadre / fonction publique),
      autres revenus et charges, apport, durée, taux.
    - Paramètres par défaut configurables : taux par durée, assurance, endettement HCSF 35 %,
      frais de notaire 7,5 % dans l'ancien et 2,5 % dans le neuf.
    - Sortie : **prix d'achat maximal frais compris**, mensualité, et hypothèses écrites en
      clair. C'est ce qui produit « Votre budget ressort à 234 700 €… ».
    - La conversion brut → net est explicite. La capture mélange « 3K8 brut » et « 3 800 €
      net » ; notre outil le dira.
  - `rent_capacity` : loyer maximal (tiers du net, garanties usuelles).
  - `search_cache` : vient du Lot 1.
  - `playbook.py` est mis à jour avec une fiche « budget » qui enchaîne budget → zone →
    `search_cache` → `present_listings`.
- **Streaming SSE** `POST /api/v1/chats/{id}/messages`. Événements : `token`, `tool_start`,
  `tool_end`, `ui_block`, `usage`, `done`, `error`.
- Persistance : tables `chats`, `messages`, `tool_calls`, `usage` (tokens et coût estimé par
  utilisateur).
- Tests :
  - **faux fournisseur scriptable** compatible OpenAI (FastAPI de test) et faux Anthropic
  - contrats de format d'outils
  - instantané de `list_tools` du MCP versionné : tout diff casse la CI
  - injection de prompt : une description qui demande `proxy_fetch` → refus
  - hypothesis sur `borrowing_capacity` : monotone en revenu, décroissant en taux, jamais
    négatif
  - mutation testing sur `borrowing.py`

### Lot 5 — Interface de chat (captures 1, 2 et 5)
- Page chat avec composeur en bas « Répondre à Assistant… » : bouton `+` (pièce jointe ou
  document), sélecteur de modèle « Rapide », micro.
- Réponses en markdown, **« N appels d'outil › »** dépliable (nom, arguments, durée,
  résultat abrégé), cartes `present_listings` et budget, bouton « aller en bas ».
- **Vue scindée redimensionnable** : « Ouvrir à droite » charge l'explorateur pré-filtré dans
  le panneau droit.
  - Bandeau « 10 annonces choisies par l'assistant », « Voir toutes les annonces ».
  - En-tête avec titre (« Boulogne-Billancourt »), boutons ouvrir en plein écran et fermer.
  - Correction d'un défaut visible sur la capture 1 : le panneau doit hériter du mode
    (Vente) de la demande, pas afficher Location.
- En-tête du chat : partager (lien lecture seule interne), réglages, nouveau chat.
- Chats récents : renommage automatique par le modèle, recherche.
- Tests :
  - E2E des scénarios des captures (« appartement Paris, 22 ans, 3 800 brut, travail à
    Boulogne » ; « appartements vue mer à La Ciotat ») avec le **faux LLM déterministe**
  - visuel
  - axe
  - reprise après coupure SSE

### Lot 6 — Page Carte (capture 4)
- Portage de `map.js` / `panels.js` en composants React (maplibre-gl npm).
- **Choroplèthe par commune** « PRIX DE VENTE (€/M², VENTES) · ZONE AFFICHÉE », légende en
  6 classes. Les **bulles orange** donnent le nombre d'annonces actives par commune.
  - Données : contours communaux simplifiés (geo.api.gouv / Admin Express), ingérés une fois
    par un job `docker/geo/build_communes.py` dans DuckDB, joints aux médianes DVF.
  - Endpoint `GET /api/v1/map/communes?bbox&kind`.
  - Au fort zoom, bascule automatique vers les mailles H3 existantes (`/api/cells`).
- Barre de recherche « Décrivez le bien : maison 3 chambres avec jardin à Rennes ». Elle passe
  par le LLM, qui convertit la phrase en filtres puis centre la carte.
- Filtres, Vente/Location, Liste/Carte, outils de couches.
- Fond **Plan / Satellite** (ESRI) / **3D** (extrusion des bâtiments OpenFreeMap).
- **Ensoleillement** (lot 6b, optionnel) : curseur heure/date, position du soleil (suncalc) et
  ombrage des bâtiments 3D.
- Clic sur une commune ou une maille : dossier latéral. Clic sur une bulle : liste filtrée.
- Tests :
  - **tap compare** : nouvelles routes v1 et `/legacy/api/cells|listings` doivent renvoyer les
    mêmes résultats sur le fixture
  - benchmark des requêtes bbox
  - E2E carte (canvas présent, légende, clic → panneau)

### Lot 7 — Agents
- Table `agents` : nom, initiales et couleur, description, prompt système, liste blanche
  d'outils, modèle par défaut, système ou personnel.
- Agents fournis (`agents_seed.py`) : **L'Analyste foncier**, **L'Assistant compromis**,
  **Le Clerc de contexte**, Le Chasseur d'affaires, Le Conseiller budget, L'Investisseur
  locatif, L'Expert auto, L'Analyste de zone (« Voir les 5 autres »). Chacun est bâti sur une
  fiche de `playbook.py`.
- Page Agents (liste, création, édition, test). Démarrer un chat avec un agent.
- Tests : la liste blanche est appliquée côté serveur ; contrat du prompt (instantané).

### Lot 8 — Documents
- Envoi de PDF (compromis, diagnostics, offre de prêt) :
  - taille max, détection du type par contenu, stockage hors webroot par utilisateur
  - extraction de texte (pypdf)
  - liste et suppression
- Joindre un document à un chat via `+`. L'Assistant compromis lit le document comme
  **données**, avec découpage si le texte est long.
- Tests :
  - fuzz de fichiers malformés
  - polyglottes et zip bombs refusés
  - isolation entre utilisateurs

### Lot 9 — Notifications et alertes
- Une **recherche sauvegardée** peut s'abonner aux nouvelles annonces et aux baisses de prix
  (vue `price_cuts`).
- `arpent-worker` (simple boucle, voir les notes du lot 9) compare depuis le dernier passage, **sans
  scraper**. Les données viennent de l'indexeur et du timer de rafraîchissement existants.
- Il écrit dans la table `notifications`.
- Badge de la barre latérale, page Notifications (lu / non lu), e-mail SMTP optionnel.
- Tests :
  - worker sur fixture avec horloge figée
  - idempotence : pas de doublon au relancement
  - test de chaos : base indisponible

### Lot 10 — Accueil, quotas, administration
- **Accueil** : reprendre une conversation, recherches sauvegardées, nouveautés, raccourcis
  vers les agents.
- **Quota « Votre mois »** : tokens ou coût estimé par utilisateur par mois, limite fixée par
  l'admin. Blocage doux à 100 % avec message.
- **Admin** :
  - invitations, utilisateurs, quotas
  - état des fournisseurs (bouton « tester la connexion »)
  - état du MCP et des bases
  - dépense BrightData (`budget.py`)
- **Tarifs** : page statique.
- Tests : calcul et remise à zéro du quota ; endpoints admin interdits aux non-admins.

### Lot 11 — Déploiement et tests d'exploitation
- `deploy/Dockerfile` multi-stage : node build → image python avec `frontend/dist`. Image
  `arpent-mcp` séparée.
- `deploy/compose.yml` : api, mcp, worker, caddy (TLS) ; profils `postgres` et `ollama`
  optionnels ; volumes listings.db / dvf / app.db.
- Healthchecks ; endpoint `/metrics` Prometheus ; logs JSON ; OpenTelemetry optionnel (spans
  LLM et outils).
- Sentry ou GlitchTip optionnel.
- **Feature flags** par variable `FEATURE_*` ou table `flags`.
- `release.yml` :
  - images GHCR, SBOM, trivy
  - déploiement staging + smoke
  - approbation manuelle → prod
  - rollback = tag précédent

---

## Batterie de tests (grille de la capture → outils concrets)

| Catégorie (capture) | Implémentation | Quand |
|---|---|---|
| Unit tests | pytest (backend), Vitest (front) | chaque PR |
| Functional tests | httpx/TestClient sur `/api/v1/*`, outils MCP via transport mémoire | PR |
| Component tests | Vitest + Testing Library | PR |
| Fuzz tests | schemathesis (OpenAPI) ; hypothesis sur parseurs leboncoin, `filter_sql`, `url_safety`, upload PDF | PR (court), nightly (long) |
| Property based | hypothesis : `borrowing_capacity`, scoring, filtres, pagination | PR |
| Formal verification | hors périmètre ; remplacé par des invariants hypothesis documentés | — |
| Static analysis | ruff, mypy (strict sur les nouveaux paquets), tsc, ESLint, bandit, semgrep, CodeQL | PR |
| Mutation tests | mutmut (budget, scoring, filtres) + Stryker (utils front) | hebdo |
| Coverage | pytest-cov + Vitest coverage, seuils par paquet, résumé dans la PR | PR |
| Benchmark | pytest-benchmark (`search_cache`, `score_batch`, mesh) + github-action-benchmark, alerte au-delà de +20 % | PR + nightly |
| Contract tests | instantané `list_tools` MCP ; OpenAPI à jour + client TS régénéré sans diff ; adaptateurs LLM contre faux serveurs | PR |
| Lint tests | ruff, ESLint, Prettier, hadolint, actionlint, yamllint | PR |
| Acceptance tests | Playwright : scénarios des captures avec faux LLM déterministe | PR |
| Regression tests | captures visuelles Playwright (`toHaveScreenshot`) de chaque page, en sombre et en clair | PR |
| Smoke tests | `docker compose up` → healthz, login, une recherche, MCP initialize/list_tools | PR (job build) + après déploiement |
| Usability / UI-UX | @axe-core/playwright, Lighthouse CI (budgets perf/a11y), viewports mobile et desktop | PR (axe), nightly (Lighthouse) |
| Penetration tests | OWASP ZAP baseline sur la pile compose ; pip-audit, npm audit, trivy, gitleaks | nightly + PR (audits) |
| Threat modeling | `docs/THREAT_MODEL.md` (STRIDE : injection de prompt, SSRF images, abus de coût LLM/BrightData, IDOR) ; un test par mitigation | revu à chaque lot |
| Performance tests | k6 (recherche, carte, chat avec faux LLM) | nightly |
| Integration tests (deploy) | pile réelle api+mcp+worker+Postgres en services GitHub ; extensions DuckDB réelles quand le réseau le permet | PR (main) + nightly |
| Tap compare | anciennes routes `/legacy` contre v1 sur le même fixture (Lot 6) | PR |
| Load tests | k6 en montée de charge | nightly |
| Shadowing | « teeing » LLM : même conversation rejouée sur un 2ᵉ modèle, écarts journalisés (éval) | nightly, si secrets présents |
| Config tests | validation de `providers.yaml`, complétude de `.env.example`, `docker compose config`, Alembic `check` | PR |
| Soak tests | k6 30 min à faible débit ; surveillance mémoire et connexion DuckDB | nightly |
| Canarying / feature flags | flags `FEATURE_*`, staging avant prod, retour arrière par tag | release |
| Monitoring / exception tracking | `/metrics`, healthchecks, Sentry/GlitchTip optionnel, alerte ntfy/e-mail | prod |
| Logs / tracing / profiling | logs JSON, OpenTelemetry, py-spy à la demande | prod |
| Chaos testing | toxiproxy : MCP coupé, LLM lent, DuckDB absent → l'interface se dégrade proprement | nightly |
| A/B tests | variantes de prompt d'agent via flags + évaluation offline | plus tard |
| Real user monitoring | web-vitals envoyées à `/api/v1/rum` | prod |
| Auditing | table `audit_log` + test qu'elle est remplie | PR |
| Évals LLM (ajout) | questions de référence (budget, vue mer, terrain) notées automatiquement contre un vrai modèle | nightly, si secrets présents |

### Workflows GitHub
- `ci.yml` (PR et push) :
  - `lint-py`, `typecheck`
  - `test-py` (matrice 3.11 / 3.12 / 3.13 + couverture)
  - `test-front`, `contract`, `security-audit`
  - `build` (wheel avec front, image docker)
  - `e2e` (Playwright + visuel + axe)
  - `smoke` (compose)
  - `integration` (Postgres en service)
- `nightly.yml` : mutation, fuzz long, k6 load et soak, ZAP, Lighthouse, chaos, évals LLM,
  extensions DuckDB réelles, tendance des benchmarks.
- `release.yml` (tag) : build, push GHCR, trivy, SBOM, staging, smoke, approbation, prod.
- `codeql.yml`, `dependabot.yml` (pip, npm, actions, docker).

---

## Fichiers clés touchés
- Modifiés :
  - `arpent/server.py` : enregistrement de `search_cache`, `borrowing_capacity`,
    `rent_capacity`
  - `arpent/playbook.py` : fiche budget
  - `arpent/store.py` : migration v5 `images`, et `upsert_listings`
  - `arpent/web/data.py` : extension de `filter_sql` (plein texte, vendeur, tri)
  - `pyproject.toml`, `.github/workflows/ci.yml`, `.env.example`, `README.md`,
    `docs/ARCHITECTURE.md`
- Nouveaux : `arpent/{api,appdb,assistant,worker,tools}/`, `frontend/`, `e2e/`,
  `perf/`, `deploy/`, `docs/TESTING.md`, `docs/THREAT_MODEL.md`.
- Conservés : `arpent/web/` sous `/legacy` jusqu'à la fin du Lot 6, puis retiré (avec
  l'accord de l'utilisateur) ; `run_mcp.sh` intact.

## Vérification (de bout en bout, à chaque lot)
1. `.venv/bin/python -m ruff check .` et `.venv/bin/python -m pytest -q` : ~460 tests
   existants plus les nouveaux, tous verts.
2. `cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build`.
3. `npx playwright test` contre `arpent-api` lancé sur le fixture avec
   `ARPENT_LLM_PROVIDER=fake`.
4. `docker compose -f deploy/compose.yml up -d`, puis le script `deploy/smoke.sh` : healthz,
   login, recherche, `initialize`/`list_tools` MCP, un message de chat avec le faux LLM.
5. Lancement réel (skill `run`) et captures d'écran comparées aux photos de référence. Un
   récapitulatif pass/fail est livré à la fin de chaque lot.
6. CI GitHub verte sur la branche `claude/vibrant-brahmagupta-1vh1bz` avant tout passage au
   lot suivant.

Ordre conseillé : 0 → 1 → 2 → 3 → 4 → 5 (le MVP utilisable : explorer + chat) → 6 → 7 → 8
→ 9 → 10 → 11. Le Lot 11 peut démarrer en parallèle à partir du Lot 5.
