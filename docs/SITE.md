# Le site web

Le site (`arpent-api`) : explorateur d'annonces, carte, assistant IA branché sur
le serveur MCP, agents, documents, alertes et administration. Pour le
déployer, voir [l'exploitation](EXPLOITATION.md#déployer-le-site--deploy).

---

## Site web — `arpent-api` → http://127.0.0.1:8003

Le site a été construit par lots, décrits dans le [plan](PLAN-WEB.md).
`arpent-api` (FastAPI) sert :

- la coque React (`frontend/`) avec, sur `/annonces`, **l'explorateur
  d'annonces** : barre de recherche en texte libre (« appartement vue mer à
  La Ciotat moins de 400k ») avec dictée vocale, puces de filtres retirables,
  tiroir de filtres, Vente/Location, tri (récentes, décote, prix, €/m²),
  vue liste ou carte, cartes avec mosaïque de photos, DPE et badge
  « Opportunité, x % sous le marché » ; et sur `/annonces/:id` la fiche
  (photos, caractéristiques, historique du prix relevé à chaque passage,
  **prix d'offre conseillé** pour une vente, médiane locale, prix au m² à
  chaque échelle, ventes DVF comparables). L'état de la recherche est dans l'URL : une
  recherche se partage par son lien ;
- des **comptes sur invitation** : favoris, recherches sauvegardées et vues
  récentes par personne, dans la barre latérale. Sans session, toutes les
  pages et routes `/api` répondent par la connexion (401) ;
- le **suivi d'un projet d'achat** sur `/favoris` : chaque favori à son étape
  (À étudier, À contacter, Visite, Offre, Compromis, Écarté), avec une note
  privée, une date de visite et le montant d'une offre, enregistrés sans
  bouton et modifiables aussi sur la page de l'annonce
  (`PATCH /api/v1/me/favorites/{id}`). Une annonce retirée du site reste,
  marquée. Retirer un favori qui porte une note, une date ou une offre demande
  confirmation. Deux à quatre ventes, ou locations, cochées se **comparent**
  sur `/favoris/comparer?biens=a,b` : prix, €/m², écart au marché, mensualité,
  DPE, évolution du prix, gare, école, risques… L'adresse garde la sélection,
  et une donnée absente est dite absente ;
- la **preuve qu'une ville est suivie**, au-dessus des annonces d'une recherche
  sur une ville et dans le panneau d'une commune de la carte : « bien suivie »,
  « suivie en partie » ou « pas encore suivie », et ce qui le fonde (dernière
  lecture, dernière lecture de toute la ville, annonces par site, délai entre la
  mise en ligne et la lecture, ventes ou loyers comparables). « Bien suivie »
  demande une lecture entière depuis 30 jours et une lecture depuis 48 h. Une
  recherche filtrée, un cercle ou un seul code postal sur deux ne prouvent rien
  et ne comptent pas (`arpent/coverage.py`,
  `GET /api/v1/listings/coverage?city=`, `GET /api/v1/map/coverage/{insee}`).
  « Suivre cette ville » enregistre la recherche de toutes ses annonces avec
  l'alerte des nouveautés : le worker en lit alors la page la plus récente chaque
  jour, dans son plafond de dépense. Seul le balayage d'un département
  (`python -m arpent.indexer`) lit une grande ville en entier ;
- `GET /api/v1/listings` : la recherche gratuite dans le cache (la même
  fonction que l'outil MCP `search_cache`), `GET /api/v1/listings/{id}` et
  `GET /api/v1/listings/parse?text=` (texte libre → filtres et puces, par
  règles, sans LLM) ;
- `GET /api/v1/listings/{id}/offer?works=` : combien proposer (première offre,
  offre visée, plafond), le même calcul que l'outil MCP `offer_advice`. Il part
  des ventes DVF proches, ne dépasse jamais le prix affiché, et donne la raison
  plutôt qu'un chiffre quand les ventes ne suffisent pas. Méthode et hypothèses :
  `arpent/offer.py` ;
- `GET /api/v1/img?u=` : un proxy de photos limité aux CDN des sites
  d'annonces, avec cache disque (`ARPENT_IMAGE_CACHE`, hôtes en plus :
  `ARPENT_IMAGE_HOSTS`) ;
- **l'assistant** sur `/chat` (`/api/v1/chats`, réponses en flux SSE) :
  appels d'outils dépliables, carte « Annonces à … » et vue scindée
  « Ouvrir à droite ». La réponse s'écrit sur le serveur : recharger la page,
  la quitter ou perdre le réseau ne l'arrête pas, et la page la retrouve où elle
  en est, déjà écrite et en direct. Une réponse en cours s'arrête au bouton ■ (`POST
  /chats/{id}/stop`, ce qui était écrit reste), et le message en cours de
  saisie est gardé par conversation quand on change de page. Un modèle au
  choix — auto-hébergé (Ollama, vLLM, LM Studio…) ou par clé API (Anthropic,
  OpenAI, OpenRouter…) — qui interroge ce MCP. Les fournisseurs se déclarent
  dans `providers.yaml`, à la façon d'opencode (voir
  `deploy/providers.example.yaml`) ; les clés restent dans l'environnement.
  Pour les recherches immobilières en cache, le chat partage un budget de
  32 000 caractères entre les annonces de la page, données de marché comprises.
  Les grandes pages peuvent donc contenir des fiches abrégées. Le Chasseur
  d'affaires peut relire une description complète avec `listing_facts`.
  Les photos sont chargées par le site à partir des identifiants des annonces.
  Pour la plupart des comptes, il ne travaille que sur les annonces déjà
  relevées ; les cas où le site scrape et dépense sont listés dans
  [BrightData depuis le site](#brightdata-depuis-le-site).
  « Compare ces deux appartements », « compare mes favoris de La Ciotat » :
  l'assistant affiche le tableau de `/favoris/comparer` dans sa réponse et en
  commente les écarts (deux à quatre annonces déjà relevées, favorites ou non,
  sans dépense). Rouvert plus tard, le tableau montre les chiffres du jour.
  L'assistant agit aussi sur votre compte quand vous le lui demandez : ajouter
  une annonce aux favoris, enregistrer une recherche avec son alerte (il
  demande le lieu s'il manque), dire quelles alertes vous avez. Une carte
  montre ce qui a été fait, avec « Annuler ». Retirer un favori ou couper une
  alerte attend votre clic sur la carte. La veille IA, payante, se règle
  seulement sur `/notifications`, et une recherche ne se supprime pas depuis
  le chat. Une tâche de fond ou planifiée n'a pas ces outils ;
- **la carte** sur `/carte` (`GET /api/v1/map/communes?bbox=`) : prix de
  vente au m² par commune dans la zone affichée (six classes), ou, en
  Location (`kind=for_rent`), loyer estimé au m² de la Carte des loyers
  (`ref_rents` ; à défaut la médiane de nos annonces, donnée à côté dans tous
  les cas ; voir [l'exploitation](EXPLOITATION.md)), bulles orange
  du nombre d'annonces actives, fonds Plan / Satellite / 3D, barre « Décrivez
  le bien » qui centre la carte sur la commune nommée, et panneau de commune
  avec son cadre de vie (`GET /api/v1/map/living/{insee}` : classement parmi
  les communes de même taille, cambriolages, urgences les plus proches),
  menant à l'explorateur pré-filtré. « Zones comparables » a les mêmes chiffres
  en détail, onglets Cadre de vie, Sécurité et Santé ;
- **les agents** sur `/agents` (`/api/v1/agents`) : sept assistants
  spécialisés fournis (analyste foncier, conseiller budget, investisseur locatif…),
  chacun avec son rôle et sa liste d'outils, et les vôtres (instructions,
  outils, modèle). La liste d'outils est appliquée par le serveur ;
- **les documents** sur `/documents` (`/api/v1/documents`) : vos PDF
  (compromis, diagnostics, offre de prêt), dont le texte est extrait pour
  l'assistant ; le « + » du chat en joint un à un message. C'est aussi une
  base de connaissances : un document « en mémoire » (bulletins de salaire,
  offre de prêt, relevés…) est lu par l'assistant dans toutes vos
  conversations, rangé par catégorie (devinée à l'envoi, modifiable) avec
  votre note. Stockés hors du site, un dossier par personne
  (`ARPENT_DOCUMENTS_DIR`). En tête de la page, **votre profil**
  (`/api/v1/me/profile`) : salaire, apport, crédits, foyer, projet, en texte
  libre, lu par l'assistant dans toutes vos conversations. Une image collée
  dans le chat reste dans sa conversation (supprimée avec elle) et
  n'apparaît pas ici ; l'assistant ne garde une image ou n'écrit dans le
  profil que si vous le lui demandez (« retiens que… », `update_profile`,
  `keep_document`) ;
- **les notifications** sur `/notifications` (`/api/v1/notifications`) :
  nouvelles annonces et baisses de prix des recherches sauvegardées qui ont
  une alerte, baisses de prix et retraits des **favoris** (sans rien régler ;
  l'e-mail se coche sur la page), avec un badge dans la barre latérale et, si `ARPENT_SMTP_HOST` est
  défini, un récapitulatif par e-mail. Elles sont produites par `arpent-worker`.
  Une baisse n'est dite qu'une fois à chacun, même si un favori, une recherche
  et la veille IA la voient ; une hausse ne l'est jamais.
  Une alerte simple relit les annonces déjà indexées et ne scrape jamais ; ce
  sont les relectures du worker (plus bas) qui tiennent leurs prix à jour. Une
  recherche avec la **veille IA** (case à l'enregistrement ou sur la page
  Notifications, avec nouveautés / baisses et une fréquence de 1 h à 24 h) est
  relancée en direct sur leboncoin à ce rythme — pour un admin, BrightData
  configuré, sous le plafond journalier ; l'index seul sinon, tenu à jour par
  les relectures du worker — puis ses
  nouveautés et baisses sont classées (décote DVF, rendement brut de la
  commune, risques Géorisques) et le modèle n'en notifie que les 3 meilleures,
  avec une phrase sur le pourquoi (`worker/watch.py`). Avec
  `ARPENT_VAPID_PRIVATE_KEY` (générée par `python -m arpent.worker.push
  --keys`, donnée à l'API et au worker), « Notifications sur cet appareil »
  les envoie aussi en **push** au navigateur, même site fermé ; sur iPhone, le
  site doit d'abord être ajouté à l'écran d'accueil (`worker/push.py`,
  `public/sw.js`) ;
- **l'accueil** sur `/` : une question part directement à l'assistant, et
  les conversations sont rangées par jour ; dessous, les recherches
  sauvegardées montrent leurs biens en photo, une par onglet, et les favoris
  leur description, ce que leur prix a bougé depuis l'ajout et quand il a été
  vérifié. Sur PC, tout tient dans la fenêtre, sans défilement ;
- **Tarifs** sur `/tarifs` : ce qui est gratuit et ce que l'abonnement ajoute
  (5 € par mois, `appdb/plan.py`). Gratuit : les annonces, la carte, les
  fiches, la preuve qu'une ville est suivie, les favoris, les alertes simples,
  3 questions à l'assistant une seule fois et le prix d'offre d'un seul bien.
  Abonné : 30 questions par mois (`ARPENT_QUOTA_QUESTIONS`), les documents, les
  planifications, la veille IA, le prix d'offre de tous les biens et le
  cash-flow refait avec ses chiffres. Un admin a tout, sans limite de
  questions. Ce qui est fermé se voit sous un cadenas, et le serveur le refuse
  (402, `api/paywall.py`). Il n'y a pas de paiement en ligne : un admin ouvre
  l'abonnement sur `/admin`. Le fermer met en pause les planifications et coupe
  les veilles, sans rien effacer. Les comptes d'avant l'abonnement sont abonnés
  d'office (migration 0020) ;
- **le quota de l'assistant**, montré par la jauge de la barre latérale : les
  questions, et deux plafonds qui protègent le site quel que soit le modèle, le
  coût estimé et les tokens (`ARPENT_QUOTA_USD`, `ARPENT_QUOTA_TOKENS`) ;
- **l'administration** sur `/admin` (admins seulement) : comptes, abonnements, quotas,
  invitations, état des fournisseurs, du MCP et des bases, et les
  identifiants BrightData (voir plus bas) ;
- les sondes `/healthz` et `/readyz` et le schéma OpenAPI sur `/api/docs` ;
- la carte historique sur `/legacy`, avec ses routes `/api/*` inchangées.

```bash
cd frontend && npm ci && npm run build && cd ..   # compile la SPA dans arpent/api/static
.venv/bin/arpent-api create-admin --email moi@exemple.fr   # premier compte (mot de passe demandé)
.venv/bin/arpent-api invite --email ami@exemple.fr  # lien d'invitation à usage unique
.venv/bin/arpent-api reset-link --email moi@exemple.fr  # mot de passe perdu : lien valable 24 h
.venv/bin/arpent-api
.venv/bin/arpent-worker      # alertes, toutes les ARPENT_WORKER_INTERVAL s (--once : une passe)
```

À chaque passe, le worker vérifie aussi que les annonces en cache sont toujours
en ligne, gratuitement : une requête `HEAD` sur leurs photos (`img.leboncoin.fr`,
sans DataDome ni BrightData), les favoris d'abord. Une annonce dont toutes les
photos ont disparu à deux vérifications espacées de 12 h est marquée retirée, et
ceux qui l'avaient en favori reçoivent « Annonce retirée ». Elle quitte alors
l'explorateur et la carte, mais reste un prix demandé pendant un an : cohortes
de la décote, loyers du rendement, bloc `asking_12m` du dossier. Une annonce
enregistrée sans photo (surtout celles d'avant la collecte des photos) n'a rien à
vérifier : elle quitte le site de la même façon quand aucune recherche ne l'a vue
depuis 7 jours, sauf si quelqu'un l'a en favori. Une recherche qui la revoit la
remet en ligne, avec ses photos.
`ARPENT_LIVENESS_BATCH` (500 par passe, 0 pour couper) ;
`python -m arpent.liveness --report` donne les comptes sans rien demander.

Une fois BrightData configuré, le worker relit aussi les prix : les favoris de
chacun, puis les zones des recherches avec une alerte ou une veille IA (sauf la
veille d'un admin, qui cherche déjà en direct), environ une fois par jour, sous un
plafond à lui (`ARPENT_PRICE_WATCH_USD_PER_DAY`, 0,10 $ par
défaut, 0 pour couper) et 20 lectures par jour et par personne. Détails dans
[EXPLOITATION.md](EXPLOITATION.md#relire-les-prix).

Avant un cash-flow, l'assistant a besoin du texte entier de l'annonce, dont la
base n'a souvent que l'extrait : le site lit alors sa page, une fois pour tous
(environ 0,0015 $). Pour les questions des membres, 20 pages par jour et par
personne et 0,10 $ par jour à eux tous (`ARPENT_AD_PAGES_PER_USER`,
`ARPENT_AD_PAGES_USD_PER_DAY`, 0 pour couper) ; au-delà, la carte dit que le
texte complet est à vérifier.

Pour l'assistant, lancez aussi le MCP en HTTP (`arpent-mcp --http`, écouté sur
`ARPENT_MCP_URL`, par défaut `http://127.0.0.1:8000/mcp`) et copiez `deploy/providers.example.yaml` dans
`~/.arpent/providers.yaml` (ou `ARPENT_PROVIDERS`). Un modèle peut y être
nommé seul : son nom, son contexte, sa sortie maximale, ses prix, la vision et
les outils sont lus dans la liste des modèles du fournisseur (OpenRouter,
Mistral, Anthropic), gardée un jour dans `~/.arpent/model_info.json` ; une valeur
écrite dans le fichier l'emporte. `ARPENT_MODEL_INFO=0` coupe cette lecture.

Les comptes vivent dans une base séparée de `listings.db` :
`ARPENT_APP_DB_URL` (SQLite `~/.arpent/app.db` par défaut, Postgres avec
l'extra `postgres`), migrée automatiquement au démarrage. Le cookie de session
est `Secure` : en http local, `ARPENT_COOKIE_SECURE=0`. `ARPENT_PUBLIC_URL` fixe la
base des liens d'invitation et de réinitialisation.

Sur « Mon compte » (`/compte`), chacun change son mot de passe (l'actuel est
demandé, les autres sessions sont fermées) et voit ou ferme ses sessions ; une
session inutilisée 7 jours se ferme d'elle-même. Pour un mot de passe oublié,
l'admin crée depuis `/admin` un lien à usage unique, valable 24 h, à transmettre
à la main (pas de SMTP nécessaire) ; l'admin qui a perdu le sien utilise
`arpent-api reset-link` sur le serveur. Le site tourne par défaut avec un seul
worker uvicorn, dont les limites de débit vivent dans la mémoire du processus.
Plusieurs workers (`--workers`, `WEB_CONCURRENCY`) demandent un Redis partagé
(`ARPENT_REDIS_URL`) et sont refusés au démarrage sans lui : voir
[« Plusieurs processus »](EXPLOITATION.md#plusieurs-processus--arpent_redis_url).

### BrightData depuis le site

Le panneau « BrightData » de `/admin` reçoit le jeton du Web Unlocker et sa
zone, l'ID client et les zones résidentielle et datacenter avec leurs mots de
passe, et le plafond de dépense journalier. Ils servent au serveur MCP, à
l'indexation et à la recherche en direct de l'assistant, sans redémarrage.

- Il faut une clé maître dans `.env` : `ARPENT_SECRET_KEY` (32 caractères au
  moins, `openssl rand -hex 32`). Les valeurs sont chiffrées avec elle dans
  `ARPENT_SECRETS_FILE` (par défaut `brightdata.secret` à côté de
  `listings.db`). Changer la clé rend le fichier illisible : on les ressaisit.
- Une valeur saisie n'est jamais réaffichée : le panneau dit « configuré ·
  …4f2a » (les 4 derniers caractères d'un secret ; une zone, l'ID client et
  le plafond s'affichent en clair). Seuls les champs modifiés sont envoyés,
  et « Effacer » retire une valeur.
- Une variable `BRD_*` définie dans `.env` reste prioritaire : son champ est
  grisé.
- « Tester » envoie une vraie requête par ce mode (≈ 0,002 $ pour le Web
  Unlocker), 10 tests par admin et par 10 minutes.

Explorer les annonces, la carte et les alertes simples ne scrapent jamais.
Le site ne dépense du crédit BrightData que dans les cas suivants, sous le
plafond journalier (`BRD_MAX_USD_PER_DAY`) sauf mention contraire. Laissé vide
ou à 0, il n'y a pas de plafond.

- **L'assistant d'un compte admin**, une fois le Web Unlocker ou le proxy
  résidentiel prêt, peut chercher en direct (`search`, `get_listing`,
  `dossier` avec scraping). Il essaie d'abord `search_cache` et dit quand il a
  cherché en direct. Les autres comptes restent sur les outils gratuits ; dans
  une conversation, un agent sans `search` dans sa liste n'y a pas droit.
- **Une tâche planifiée d'un compte admin** reçoit `search`, quel que soit
  l'agent, pour trouver les nouvelles annonces.
- **La veille IA d'un compte admin** relance sa recherche au rythme choisi.
  Pour les autres comptes, elle ne lit que l'index.
- **Le bouton « Tester »** ci-dessus. Le test d'un proxy, une toute petite
  réponse, ne regarde pas le plafond.

Pour voir le site sans base locale, `.venv/bin/python e2e/server.py --port 8010`
le sert sur un petit jeu de données de démonstration (celui des tests E2E),
avec le compte `demo@arpent.test` / `demo password 2026`.

### Environnement de développement (devcontainer, Coder)

`.devcontainer/` décrit un poste de développement complet, utilisable par VS
Code (Dev Containers), Coder et GitHub Codespaces :

- **Image** (`.devcontainer/Dockerfile`) : Python 3.12 et Node, sur les mêmes
  images épinglées que la production, plus git, curl et sudo. L'utilisateur
  `dev` a l'uid 1000.
- **À la création** (`.devcontainer/post-create.sh`) :
  - `.venv` avec les dépendances verrouillées (`requirements-dev.lock`) et le
    projet en mode éditable ;
  - les extensions DuckDB de la carte ;
  - `npm ci` et la compilation du site ;
  - Chromium pour Playwright.
- **Données** : `~/.arpent` (bases, documents, `providers.yaml`, coffre
  BrightData) et `~/arpent/.cache/dvf` sont des liens vers `.cache/` du dossier
  de travail, ignoré par git. Elles survivent donc à une reconstruction du
  conteneur, mais pas à la suppression de l'espace.
- **Données persistantes** : si un dossier est monté sur `/data`
  (`ARPENT_PERSIST_DIR`, fixé par `devcontainer.json`), `post-create.sh` y place
  `.env`, `.cache/lbc-cache` et `.cache/dvf`, et ne laisse que des liens dans
  l'espace. Ce que l'espace contenait est déplacé la première fois ; ce que le
  dossier contient déjà l'emporte (l'ancien contenu est mis de côté en
  `*.avant-<date>`, jamais supprimé). Supprimer puis recréer l'espace ne perd
  alors rien. Sur Coder, le modèle monte le dossier de l'hôte :

  ```hcl
  volumes {
    host_path      = "/mnt/user/appdata/lbc"   # partage Unraid, propriété uid 1000
    container_path = "/data"
  }
  ```

  Dans `/data/.env`, faites pointer les chemins vers ce dossier :
  `ARPENT_CACHE_DB=/data/lbc-cache/listings.db`, `DVF_DB_PATH=/data/dvf/dvf.duckdb`
  et `ARPENT_PROVIDERS=/data/providers.yaml`.
- **Ports** proposés : 8010 (démo), 8003 (`arpent-api`), 8000 (MCP en HTTP),
  5173 (Vite), 8002 (carte historique).

Sur **Coder** (par exemple sur un serveur Unraid), depuis un poste où la CLI
`coder` est connectée au serveur (`coder login`) :

1. **Modèle d'espace**, une seule fois : `coder templates init lbc-template`,
   choisir l'exemple Docker qui construit l'espace avec envbuilder
   (`docker-envbuilder`, « Docker (Devcontainer) » sur les versions plus
   anciennes), puis `cd lbc-template && coder templates push lbc`.
2. **Accès au dépôt**, qui est privé : envbuilder le clone lui-même. Sans
   authentification GitHub externe configurée sur le serveur Coder, ajoutez
   `ENVBUILDER_GIT_USERNAME` et `ENVBUILDER_GIT_PASSWORD` aux variables
   d'envbuilder du modèle (`main.tf`), avec un jeton GitHub à grain fin en
   lecture seule sur ce dépôt, puis repoussez le modèle. Le jeton ne va jamais
   dans le dépôt.
3. **Espace** : `coder create lbc --template lbc`, avec comme dépôt
   `https://github.com/WardenPro/arpent`. La première création prend
   quelques minutes (image, dépendances Python et npm, Chromium) ; le serveur
   a besoin d'un accès sortant vers les dépôts Debian, PyPI, npm et le CDN de
   Playwright. `coder list` montre où elle en est.
4. **Héberger** : `coder ssh lbc -- arpent-serve demo`. La démo reste en ligne
   après la déconnexion.
5. **Y accéder** depuis le poste : `coder port-forward lbc --tcp 8010:8010`,
   puis http://localhost:8010 (`demo@arpent.test` / `demo password 2026`).
6. **VS Code** (facultatif) : `coder config-ssh`, puis Remote-SSH vers
   `coder.lbc`.

`arpent-serve` (`.devcontainer/serve.sh`, installé par `post-create.sh`) lance
les serveurs dans une session à part, journaux dans `.cache/logs/` :

| Commande | Effet |
|---|---|
| `arpent-serve demo` | la démo sur 8010 : monde fictif, faux modèle, refait à neuf à chaque lancement, ouverte déjà connectée (`--auto-login`) ; avec `ARPENT_DEMO_ACCOUNT=free`, comme un compte gratuit |
| `arpent-serve site` | le site réel : `arpent-mcp --http` sur 8000 et `arpent-api` sur 8003 |
| `arpent-serve status` / `logs` / `stop` | ce qui tourne, les dernières lignes des journaux, tout arrêter |

Pour le site réel, mettez un `.env` à la racine du dossier de travail
(modèle : `.env.example`) : `arpent-serve site` le lit (une variable déjà définie
l'emporte), et le serveur MCP aussi. Créez le premier compte avec
`.venv/bin/arpent-api create-admin --email …`, puis
`coder port-forward lbc --tcp 8003:8003`. Les données restent dans `.cache/`
du dossier de travail. Tout écoute sur 127.0.0.1 : le transfert de port de
Coder passe par l'agent de l'espace.

Les ports du tableau de bord Coder ne conviennent qu'avec une URL d'accès
*wildcard* (`CODER_WILDCARD_ACCESS_URL`) : le site appelle `/api/…` à la
racine, ce qu'une application servie sous `/@utilisateur/lbc/apps/…` casse.
Sans elle, passez par `coder port-forward`. Vite (`npm run dev`) refuse par
défaut un nom d'hôte qui n'est pas `localhost` : derrière l'adresse d'une
application Coder, exportez `__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS` avec ce
nom. La pile `docker compose` (`deploy/`) n'est pas lancée dans l'espace :
elle demande Docker, qu'un espace Coder n'a pas par défaut.

La CI construit ce devcontainer à chaque PR (job « Devcontainer ») avec la
CLI officielle. Elle y lance quelques tests Python, front et un test
Playwright, puis `arpent-serve demo` depuis le dossier personnel : un script
cassé se voit là, avant d'arriver sur le serveur.

Les tests et la CI sont décrits dans [docs/TESTING.md](TESTING.md), et le
modèle de menaces dans [docs/THREAT_MODEL.md](THREAT_MODEL.md).
