# Arpent

**Trouver les biens vendus sous le prix du marché, avec un assistant IA
branché sur les données publiques.**

[![CI](https://github.com/WardenPro/arpent/actions/workflows/ci.yml/badge.svg)](https://github.com/WardenPro/arpent/actions/workflows/ci.yml)
![Python 3.11 – 3.13](https://img.shields.io/badge/python-3.11%20%E2%80%93%203.13-3776ab)
![React + TypeScript](https://img.shields.io/badge/front-React%20%2B%20TypeScript-149eca)
![MCP](https://img.shields.io/badge/protocole-MCP-f0612d)

Arpent rassemble les annonces immobilières, les compare aux
ventes réelles (DVF) et aux données publiques (DPE, Géorisques, loyers), et
les met à portée d'une question en français. Un site complet pour quelques
proches, et un serveur [MCP](https://modelcontextprotocol.io) utilisable
directement depuis Claude Desktop ou Claude Code.

![L'assistant : la question, les outils qu'il a appelés, les annonces retenues ouvertes à droite](docs/images/chat.png)

---

## Ce que fait Arpent

### Un assistant qui cherche pour vous
Posez la question comme à un agent immobilier : « un T3 avec balcon à Nancy
pour 200 000 € ? », « mon budget avec 3 800 € net ? ». L'assistant interroge
le serveur MCP (recherche dans les annonces, prix DVF, capacité d'emprunt),
montre chaque outil qu'il a appelé, et présente les annonces retenues dans une
vue scindée. Le modèle est au choix : auto-hébergé (Ollama, vLLM, LM Studio)
ou par clé API (Anthropic, OpenAI, OpenRouter…). Sept **agents** spécialisés
sont fournis (analyste foncier, conseiller budget, investisseur locatif,
chasseur d'affaires…), et chacun peut créer les siens.

![Les agents fournis avec le site](docs/images/agents.png)

### Les annonces, classées par décote
L'explorateur trie les annonces par écart au marché : chaque carte dit de
combien le bien est sous la médiane locale des ventes réelles. Recherche en
texte libre ou à la voix, filtres, vente ou location, recherches
sauvegardées avec alertes.

![L'explorateur d'annonces, trié par décote](docs/images/explorer.png)

### Une fiche qui chiffre le marché
Pour chaque bien : la médiane locale, la fourchette des prix, le prix au m² à
six échelles autour de l'adresse et les ventes comparables à proximité. Pour
une location, d'abord les loyers mensuels de biens comparables : autour du
bien, dans la commune et dans le département ; un bouton affiche les ventes.

![La fiche d'une annonce et son bloc marché](docs/images/listing.png)

### La carte des prix
Prix de vente au m² par commune dans la zone affichée, nombre d'annonces
actives, fonds plan, satellite ou 3D. Décrivez le bien (« appartement 3
pièces à Nancy ») et la carte s'y centre.

![La carte des prix au m²](docs/images/map.png)

### Et aussi
- **Accueil** : poser une question, reprendre une conversation, voir les
  premiers biens de ses recherches et ses favoris, photos comprises.
- **Alertes** : nouvelles annonces et baisses de prix des recherches
  sauvegardées, baisses de prix des favoris, dont le site relit les prix chaque
  jour ; dans le site, par e-mail et sur le téléphone.
- **Documents** : vos PDF (compromis, diagnostics, offre de prêt) lus par
  l'assistant.
- **Comptes sur invitation**, offre gratuite ou abonnement, quota de
  questions par personne, administration.
- **Thème clair et sombre**, et un site pensé pour le téléphone.

| Accueil | Thème clair | Sur téléphone |
|:---:|:---:|:---:|
| ![Accueil](docs/images/home.png) | ![Thème clair](docs/images/light.png) | <img src="docs/images/mobile.png" alt="Le chat sur téléphone" width="260"> |

> Les captures sont prises sur le jeu de démonstration : annonces fictives,
> photos remplacées par des dégradés. `npm run screenshots` (dans
> `frontend/`) les refait.

---

## Démarrer

### Essayer en local, sans rien configurer
Un petit monde de démonstration (celui des tests de bout en bout) : de vraies
requêtes, un modèle scripté, aucune clé ni réseau.

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
(cd frontend && npm ci && npm run build)
.venv/bin/python e2e/server.py --port 8010
```

Puis http://127.0.0.1:8010, avec `demo@arpent.test` / `demo password 2026`,
ou sans passer par la page de connexion avec `--auto-login` (démo seulement).

Ou dans un **devcontainer** (VS Code, Coder, Codespaces) : tout s'installe
à la création, et `arpent-serve demo` garde la démo en ligne pour un transfert
de port, voir [l'environnement de développement](docs/SITE.md#environnement-de-développement-devcontainer-coder).

### Déployer
Une image Docker, une pile `docker compose` (site, serveur MCP, alertes,
Caddy avec TLS automatique) et des conteneurs durcis : voir
[l'exploitation](docs/EXPLOITATION.md#déployer-le-site--deploy).

```bash
cp .env.example deploy/.env    # domaine, clés des fournisseurs, quotas
docker compose -f deploy/compose.yml up -d --wait
```

### Utiliser le serveur MCP seul
Dans Claude Desktop ou Claude Code : `./run_mcp.sh`, ou la configuration
décrite dans [le guide du serveur MCP](docs/MCP.md#configuration-mcp).

---

## Architecture

```
navigateur (React)
   │  HTTPS, cookie de session, flux SSE pour le chat
   ▼
Caddy ──► arpent-api (FastAPI) ──────────── app.db (comptes, chats, quotas)
             │    │
             │    └── fournisseurs LLM (auto-hébergés ou par clé API)
             ▼
          arpent-mcp (serveur MCP, HTTP + jeton) ── listings.db, DVF (DuckDB)
                                              └─ données publiques, BrightData
arpent-worker (alertes, sauvegardes) ── listings.db → app.db
```

- **Le site passe par le MCP**, exactement comme Claude Desktop : un seul
  contrat d'outils, testé une fois.
- **Le scraping payant reste sous contrôle** : le site lit les annonces déjà
  indexées. Seul un compte admin peut faire chercher en direct sur BrightData,
  par l'assistant, une tâche planifiée ou la veille IA, sous le plafond de
  dépense journalier que vous fixez
  ([les cas en détail](docs/SITE.md#brightdata-depuis-le-site)). La
  relecture quotidienne des prix (favoris, zones en alerte) a en plus son propre
  plafond, bien plus bas.
- **Les clés ne sortent pas du serveur** : celles des fournisseurs d'IA restent
  dans l'environnement. Les identifiants BrightData peuvent être saisis sur la
  page d'administration, qui les chiffre et ne les réaffiche jamais. Aucune clé
  n'est envoyée au navigateur.

Le détail est dans le [guide d'architecture](docs/ARCHITECTURE.md).

---

## Qualité et sécurité

Chaque PR passe par une CI complète avant de pouvoir être fusionnée :
- lint, typage (mypy, TypeScript), analyse de sécurité (bandit, CodeQL,
  gitleaks) ;
- tests Python sur 3.11 à 3.13, avec Postgres ;
- tests du front, contrats OpenAPI, fuzz de l'API ;
- tests de bout en bout (Playwright), accessibilité (axe) et régressions
  visuelles ;
- l'image Docker est scannée (trivy) et démarrée pour un test de fumée.

Chaque nuit : tests de mutation, charge et endurance (k6), scan OWASP ZAP,
Lighthouse, et des tests de chaos (MCP coupé, modèle muet).

Les actions et les images sont épinglées par empreinte. Le
[modèle de menaces](docs/THREAT_MODEL.md) relie chaque risque à sa parade et
au test qui la vérifie ; la grille des tests est dans
[TESTING.md](docs/TESTING.md).

---

## Documentation

| Document | Contenu |
|---|---|
| [Le site web](docs/SITE.md) | pages, comptes, fournisseurs d'IA, commandes `arpent-api` |
| [Le serveur MCP](docs/MCP.md) | outils, sources de données, installation, variables d'environnement, base DVF |
| [Exploitation](docs/EXPLOITATION.md) | déploiement, sauvegardes, indexation, rafraîchissement des prix |
| [Architecture](docs/ARCHITECTURE.md) | flux de données, frontières entre processus |
| [Tests](docs/TESTING.md) | la batterie de tests et la CI |
| [Modèle de menaces](docs/THREAT_MODEL.md) | risques, parades, tests |
| [Audit](docs/AUDIT.md) | constats de la revue de sécurité et de logique |
| [Plan](docs/PLAN-WEB.md) | l'historique de construction du site, lot par lot |

---

## À savoir

Arpent est un outil personnel. Le scraping doit respecter les conditions
d'utilisation des sites consultés, et les backends payants (BrightData) ont un
coût : un plafond journalier les coupe une fois atteint. Les chiffres de marché
sont des estimations tirées des ventes publiées et ne remplacent pas une
expertise.

## Licence

[MIT](LICENSE).
