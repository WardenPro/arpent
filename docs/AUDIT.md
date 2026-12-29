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
3. **Débit de la carte.** Traité pour le verrou (décembre 2026) : `duck.py`
   garde une connexion DuckDB partagée, et chaque lecture s'exécute sur son
   propre curseur, en même temps que les autres. Le verrou ne couvre plus que
   l'ouverture, la fermeture et le remplacement du fichier DVF, qui attend la
   fin des lectures en cours. `perf/bench_duck.py` mesure le débit selon le
   nombre de threads, sur un monde construit sur place :

   ```bash
   .venv/bin/python perf/bench_duck.py --query grid --sales 2000000            # table telle que construite
   .venv/bin/python perf/bench_duck.py --query grid --sales 2000000 --sorted   # rangée par (res, cell)
   ```

   Lectures par seconde sur 2 millions de ventes et 1,2 million de mailles,
   sous un quota de 2 CPU (celui du conteneur de l'API), sur une machine
   partagée, donc bruitée. `grid` est la requête du maillage sans son contour,
   `summary` le résumé de la vue :

   | Lecture | `dvf_h3` | Threads | Avant | Après | p95 avant | p95 après |
   | --- | --- | --- | --- | --- | --- | --- |
   | `grid` | telle que construite | 4 | 43 | 52 | 121 ms | 108 ms |
   | `grid` | telle que construite | 16 | 41 | 58 | 456 ms | 521 ms |
   | `grid` | rangée | 4 | 239 | 325 | 26 ms | 26 ms |
   | `grid` | rangée | 16 | 195 | 237 | 140 ms | 153 ms |
   | `summary` | telle que construite | 4 | 49 | 83 | 147 ms | 78 ms |
   | `summary` | telle que construite | 16 | 43 | 92 | 497 ms | 323 ms |
   | `summary` | rangée | 4 | 184 | 329 | 31 ms | 24 ms |
   | `summary` | rangée | 16 | 167 | 247 | 118 ms | 121 ms |

   Ce que ces chiffres disent :

   - **Les curseurs seuls rapportent peu sur le maillage tel qu'il est
     construit.** La requête y balaie toute la table et occupe déjà les deux
     CPU à elle seule : d'une campagne à l'autre le gain à 4 threads va de
     −13 % à +21 %, dans le bruit, et le p95 ne s'améliore pas.
   - **Ranger `dvf_h3` par `(res, cell)` est le gain principal** (4 à 6 fois
     plus de lectures, avec ou sans verrou), et les curseurs s'y ajoutent :
     +36 % sur `grid`, +79 % sur `summary` à 4 threads. Le banc range sa
     propre copie (`--sorted`) ; les constructeurs de `docker/dvf/` ne le font
     pas encore.
   - **Un seul thread va aussi vite qu'avant**, au bruit près.
   - **Python plafonne le reste.** Il ne fait tourner qu'un thread à la fois :
     la conversion des lignes en dictionnaires, et `scoring.sale_warning`
     appliqué à chaque annonce de chaque réponse (plus du tiers du temps de
     `listings`). Sur le monde par défaut du banc (300 000 ventes), un
     déplacement complet de la carte (`view` : résumé, maillage,
     1 500 annonces) passe de 11,8 à 15,0 par seconde à 4 threads et de 11,8
     à 12,9 à 16, où son p95 n'est pas meilleur qu'avant.
   - **Le contour des mailles n'a pas pu être mesuré.** Sans l'extension `h3`
     il est calculé en Python (`tests/h3_shim.py`), et `cells` ne monte alors
     pas avec les threads. Le banc est à relancer sur une machine qui a
     l'extension.

   **Une seule connexion sur le fichier DVF par processus.** Les lectures de
   référence (ventes autour d'un bien, loyers, taxe foncière, index des
   communes et des gares) prennent elles aussi un curseur de cette connexion
   (`duck.reader`, derrière `opendata._open_duckdb()`), au lieu d'ouvrir
   chacune la leur. DuckDB garde une instance par chemin tant qu'une connexion
   la tient : une connexion ouverte pendant un remplacement du fichier faisait
   recevoir l'ancien fichier à la suivante, et la première lecture de la carte
   échouait alors sur « database with name "lbc" already exists ». Un
   remplacement attend maintenant la fin de toutes les lectures, celles de
   référence comprises. Ce qu'il en coûte de se faire remettre le fichier et de
   le rendre (`--query handout`, 300 000 ventes, quota de 2 CPU, machine
   chargée) :

   | Processus | Avant | Après |
   | --- | --- | --- |
   | la carte tient déjà le fichier ouvert (l'API) | 2,3 ms | 0,4 ms |
   | aucune autre lecture (`--reference-only`, le serveur MCP) | 61 ms | 0,5 ms |

   Sur la référence locale d'une page de 40 annonces (`--query markets`,
   autour de 200 ms sur cette machine), le gain n'est visible que dans le
   second cas (225 ms → 148 ms) ; dans le premier il reste dans le bruit.

   À savoir pour la suite :

   - **Un processus garde le fichier ouvert dès sa première lecture.** Une
     reconstruction arrive donc par remplacement du fichier, comme le fait
     `arpent-init`, jamais par écriture dans le fichier en place pendant
     qu'un serveur tourne.
   - **Aucune autre connexion ne doit rester ouverte sur ce fichier dans le
     processus** : elle garderait l'ancien fichier en vie après un
     remplacement. Dans le paquet, seuls `duck.py` et `bootstrap.py` (qui
     tourne dans un processus à lui) ouvrent un fichier DuckDB ; un test le
     vérifie.
   - **Les extensions et les annonces n'arrivent qu'avec la carte.** Une
     lecture de référence répond sans `h3`, sans `sqlite` et sans
     `listings.db`. Les annonces ne sont attachées que si leur fichier
     existe : attaché sans exister, il ferait échouer tout parcours du
     catalogue (`duckdb_tables()`), y compris celui des lectures de
     référence. Si le fichier disparaît après coup, ces parcours échouent
     jusqu'à son retour.

   Les gains suivants, dans l'ordre : ranger les tables à la construction,
   calculer `sale_warning` une fois à l'indexation, puis servir l'API par
   plusieurs processus, ce qui demande de sortir du processus les limiteurs de
   débit (`api/ratelimit.py`). `threads` de DuckDB reste à sa valeur par
   défaut, qui suit déjà le quota de CPU du conteneur. Reste aussi : le
   classement automobile reconstruit les modèles de cohortes pour chaque vue ;
   un cache invalidé après indexation serait un gain mesurable.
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
