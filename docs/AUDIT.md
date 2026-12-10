# Audit du dépôt Arpent

Date : 28 septembre 2026. Base : `7dccca1` (`main`). Périmètre : outils MCP,
adaptateurs de scraping, cache et stockage, calculs de classement, API et page
web, scripts d'exploitation, packaging et dépendances Python. L'audit combine
lecture statique, recherche des entrées et sorties sensibles, tests hors ligne,
lint, construction d'une roue Python et `pip-audit` sur l'environnement installé.
Les échanges avec Leboncoin, SeLoger et BrightData n'ont pas été rejoués : ils
demandent des accès réels et peuvent être facturés.

## Constats priorisés

| Priorité | Constat et impact | État dans cette branche |
| --- | --- | --- |
| P1 | Le registre d'adaptateurs cherchait `leboncoin.fr` ou `seloger.com` n'importe où dans l'URL. Une URL contrôlée par un appelant pouvait diriger le navigateur ou le proxy vers un autre hôte. | Corrigé : schéma, hôte et sous-domaines canoniques sont validés dans `url_safety.py`. |
| P1 | `proxy_fetch` acceptait toute URL, suivait les redirections et ne bornait pas les paramètres de requête. Risque d'accès aux adresses internes via un proxy facturé et d'appels coûteux inattendus. | Corrigé : seuls les hôtes des adaptateurs ou explicitement autorisés sont admis ; adresses locales et spéciales rejetées ; redirections coupées ; méthode, délai et taille de l'extrait bornés. |
| P1 | La vérification des certificats TLS du proxy rotatif était désactivée par défaut. Un intermédiaire pouvait altérer les annonces ou les réponses API. | Corrigé : vérification activée par défaut, CA configurable avec `BRD_PROXY_CA_BUNDLE`, dérogation explicite `BRD_PROXY_INSECURE=1` signalée au démarrage. À valider sur la zone BrightData réelle. |
| P1 | Le plafond de dépense BrightData passait en mode illimité si sa valeur était mal formée ou si le journal SQLite était illisible ; une écriture ratée faussait les appels suivants. | Corrigé : une configuration invalide ou un journal indisponible bloque les appels payants si un plafond est défini. |
| P1 | L'annulation du propriétaire ou d'un autre appel du cache « single flight » pouvait laisser des requêtes concurrentes bloquées ou annuler leur résultat commun. | Corrigé : attente protégée et propagation de l'annulation aux autres appels ; tests de concurrence ajoutés. |
| P2 | Le chemin SQLite configurable était inséré sans échappement dans `ATTACH` DuckDB. Un apostrophe cassait la requête ; une valeur hostile pouvait en modifier la syntaxe. | Corrigé : échappement du littéral SQL. |
| P2 | Les chemins `~/...` conseillés par le README n'étaient pas développés dans les modules de stockage ; ils pouvaient créer un dossier nommé `~` sous le projet. | Corrigé : expansion du répertoire personnel pour SQLite et DVF, y compris la configuration typée. |
| P2 | Certaines erreurs du proxy pouvaient inclure son URL et donc son mot de passe dans une réponse MCP. | Corrigé : message de transport expurgé avant propagation ; test avec mot de passe encodé. |
| P2 | La page mélangeait 1 800 lignes de HTML, CSS et JavaScript, avec des actions `onclick` dans des fragments HTML construits depuis les données d'annonces. Les protections dépendaient d'un nettoyage ponctuel des identifiants. | Corrigé : fichiers séparés, actions par attributs de données et délégation d'événements, CSP, en-têtes de sécurité et intégrité SHA-384 des ressources MapLibre. |
| P2 | La roue Python omettait entièrement les fichiers statiques ; un lancement depuis un paquet installé ne pouvait pas servir la page. | Corrigé : `package-data` explicite, contenu de la roue vérifié. |
| P2 | Les filtres texte SQL interprétaient `%` et `_` comme jokers ; certaines valeurs élargissaient la recherche. `NaN` et l'infini pouvaient entrer dans plusieurs paramètres. | Corrigé : recherche littérale par `strpos`, égalité exacte, nombres finis et bornes pour bbox, résolution, coordonnées et limites. |
| P2 | `run_mcp.sh` était lié à `/home/ubuntu/lbc` et terminait globalement des processus MCP et Chromium à chaque démarrage. Un autre service local pouvait être interrompu. | Corrigé : lancement relatif au dépôt, sans arrêt global des processus ; affichage et journal configurables. |
| P2 | Le calcul de distance automobile recalculait les étendues année/kilométrage pour chaque candidat trié. Sur une cohorte de taille *n*, ce travail répétitif coûtait O(n²). | Corrigé : étendues calculées une fois par cohorte. |

## Points à traiter avant une exposition ou une montée en charge

1. **Accès web public.** Le service écoute `127.0.0.1` par défaut. Un
   `--host 0.0.0.0` rend les annonces en cache et l'API accessibles sans
   authentification. Mettre un proxy avec authentification et limitation de
   débit avant tout déploiement public. L'API `/api/risks` déclenche aussi des
   appels aux services Géorisques ; elle ne doit pas être ouverte sans contrôle.
2. **Plafond de dépenses approximatif.** Chaque requête vérifie le total avant
   l'envoi, puis inscrit son coût après réponse. Plusieurs requêtes simultanées
   peuvent donc dépasser le plafond de leur coût cumulé en vol. Un plafond
   strict demanderait une réservation atomique en base et une estimation de
   coût par transport.
3. **Débit de la carte.** `duck.py` sérialise toutes les requêtes derrière une
   connexion DuckDB et un verrou. C'est adapté à un utilisateur local. Pour
   plusieurs clients, mesurer le temps des requêtes puis ouvrir des connexions
   de lecture par travailleur. Le classement automobile reconstruit également
   les modèles de cohortes pour chaque vue ; un cache invalidé après indexation
   serait le prochain gain mesurable.
4. **Déploiement reproductible.** Les dépendances Python ont des bornes basses
   mais pas de fichier de verrouillage. Le constructeur DVF utilise sa propre
   version de DuckDB, et les extensions H3/SQLite peuvent demander un accès
   réseau au premier démarrage. Pour un conteneur sans réseau sortant, verrouiller
   les versions et préinstaller les extensions compatibles avec le moteur.
5. **Modules encore volumineux.** `server.py`, `store.py` et `opendata.py`
   concentrent plusieurs responsabilités. Le découpage recommandé est décrit
   dans [ARCHITECTURE.md](ARCHITECTURE.md). Le présent changement extrait le
   classement de `web/data.py` et sépare l'interface sans modifier d'un coup
   tous les contrats MCP et SQL.

## Dépendances et secrets

- `pip-audit` n'a trouvé aucune vulnérabilité connue parmi les dépendances
  installées le 28 septembre 2026. Le paquet local `arpent-mcp` est ignoré par cet
  outil ; l'image DVF et les ressources JavaScript externes ne sont pas couvertes
  par ce résultat. L'audit est une photographie, pas une garantie future.
- Les fichiers d'environnement sont ignorés par Git et `.env.example` ne
  contient aucun identifiant réel. La constante de clé Leboncoin dans l'adaptateur
  est une clé publique intégrée au client web du site, pas un secret BrightData.
  L'historique Git et d'éventuels fichiers locaux non suivis n'ont pas été
  inspectés pour une fuite passée.
- Bandit a signalé 0 constat de sévérité haute, 28 moyens (`B608`, SQL
  construit avec des fragments) et 46 faibles. Les 28 requêtes ont été revues :
  valeurs passées comme paramètres, identifiants et fragments issus de constantes
  ou de listes autorisées ; le cas réel du chemin `ATTACH` a été corrigé. Les
  `except Exception: pass` signalés en faible sévérité concernent surtout les
  interactions facultatives du navigateur ; ils méritent des journaux de
  diagnostic lors d'un prochain travail sur les adaptateurs.

## Vérification

Commandes : `python -m pytest -q` (**515 réussis**), `python -m ruff check .`,
`node --check` sur les quatre fichiers JavaScript, construction et inspection
de la roue, `python -m pip_audit` et Bandit. Un chargement dans Edge sans
interface a confirmé l'absence d'erreur JavaScript ou de violation CSP et le
fonctionnement d'une commande de panneau. Les tests sont hors ligne et couvrent
les nouvelles validations, l'annulation du cache, la politique web et la limite
de dépenses.
La seule alerte de test restante provient de la dépréciation de `httpx` dans
`starlette.testclient` ; elle n'indique pas un test en échec.
