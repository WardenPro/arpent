# Arpent — MCP scraper immobilier & auto

## Règle d'or : pour le moment, seulement l'immobilier

Décision du propriétaire (30 décembre 2026) : tant qu'il ne dit pas le contraire,
le travail porte sur les biens immobiliers (ventes, locations, terrains,
parkings). L'auto est hors périmètre.

- **Rien de neuf côté auto** : ni fonction, ni correctif, ni optimisation, ni
  question au propriétaire sur les annonces de voitures.
- **Un problème vu côté auto se note, sans plus** : une ligne dans le message de
  fin de tâche, pas de sous-agent. C'est la seule exception à « Un problème vu
  est un problème traité ».
- **Le code auto existant reste en place** et ses tests restent verts : on ne le
  supprime pas, on ne le désactive pas, et on n'y touche que si un changement
  immobilier le casse.
- **Dans un fichier ou une règle que les deux partagent**, l'immobilier décide.

## Code intelligence : utiliser CodeGraph en premier

Ce dépôt est indexé par **CodeGraph** (`.codegraph/` à la racine). Pour comprendre,
localiser ou modifier du code, **utilise CodeGraph AVANT** `grep`/`find`/lecture de
fichiers. Il renvoie le code source verbatim des symboles pertinents + les appelants
+ les chemins d'appel, en un seul appel — plus précis et moins coûteux qu'une boucle
grep/Read.

- **Question sur le code** (« comment marche X », « où est défini Y », architecture,
  bug, survol d'une zone) → `codegraph_explore "<symboles ou question>"` EN PREMIER.
  C'est presque toujours le seul appel nécessaire.
- **Un symbole précis + ses appelants**, ou lire un fichier entier numéroté →
  `codegraph_node <symbole-ou-fichier>`.
- **Avant d'éditer un symbole** → passe par `codegraph_explore` pour voir la
  « blast radius » (qui l'appelle, quels tests le couvrent) avant de toucher au code.
- Les outils MCP `mcp__codegraph__*` sont approuvés et whitelistés dans
  `.claude/settings.json`. S'ils sont différés, charge-les via tool search.
- Fallback shell : `codegraph explore "<...>"` / `codegraph node <...>` impriment
  la même sortie.
- **Clone neuf (CI, Claude Code sur le web) : CodeGraph est absent.** `.codegraph/`
  est un index généré, donc gitignoré, et le binaire n'est pas installé par le hook
  de démarrage. Dans ce cas la règle « CodeGraph d'abord » ne s'applique pas — passe
  directement à `Grep`/`Read`, sans perdre un tour à chercher un outil qui n'est pas
  là. Ne réindexe pas : construire le graphe coûte plus que la recherche qu'il
  remplace pour une session ponctuelle.

## Bootstrap

`.claude/hooks/session-start.sh` (enregistré dans `.claude/settings.json`) crée
`.venv/` et installe `-e ".[dev]"` sur les machines distantes uniquement. Le Python
système des images distantes est géré par apt : `pip install -e .` y échoue sur
`Cannot uninstall PyJWT`. Utilise toujours `.venv/bin/python`, ou source le PATH que
le hook écrit dans `$CLAUDE_ENV_FILE`.

Deux dépendances ne sont pas satisfiables sans réseau sortant : les extensions DuckDB
`h3` et `sqlite` (voir `arpent/duckdb_ext.py`). Les tests qui en dépendent
tournent alors sur les substituts de `tests/h3_shim.py` (extra `dev`) ; hors tests,
exporte `ARPENT_DUCKDB_EXTENSION_REPO` vers un miroir local.

Ne tombe sur `Read`/`Grep` bruts que pour confirmer un détail précis que CodeGraph
n'a pas couvert, ou pour éditer/déboguer des lignes ciblées. Cette règle s'applique
aussi aux sous-agents — inclus-la dans tout prompt de sous-agent impliquant
l'exploration de code.

> Note : le bloc `<!-- CODEGRAPH_START -->` dans `.claude/CLAUDE.md` est auto-généré
> par CodeGraph et peut être régénéré ; ce fichier-ci est la source de vérité projet.

## Flux de travail : tout passe par une pull request

`main` est protégée : pas de push direct, pas de force-push, pas de suppression,
et une PR ne se fusionne que lorsque les contrôles CI requis sont verts.

Claude conduit chaque changement jusqu'à la fusion, mais n'ouvre la PR qu'après
avoir montré le résultat au propriétaire et obtenu son accord :

1. **Branche** : travailler sur une branche `claude/<sujet>` (jamais sur `main`),
   en commits petits et lisibles ; un lot du [plan web](docs/PLAN-WEB.md) = une PR.
   Rien n'est poussé avant l'accord de l'étape 3.
2. **Vérifier vite** : avant de montrer, seulement les contrôles rapides du
   changement : le lint (ruff, ESLint, tsc) et les tests des fichiers touchés
   (`pytest tests/test_<sujet>.py`, `npx vitest run <fichiers>`), plus la
   compilation du front quand la démo doit le servir. Les contrôles longs
   (`verify.py` complet, E2E, mutation) attendent le oui de l'étape 3 : le
   propriétaire voit le résultat sans attendre qu'ils tournent.
3. **Montrer, puis demander** : le message de fin de tâche montre le changement
   (l'URL où le voir quand le site change, voir « Fin de tâche » ; sinon ce que
   fait le diff) et pose une seule question : ouvrir la PR ? Dans l'app de
   bureau, c'est la question du bilan de fin de tour, avec un bouton « Ouvre la
   PR ». Tant que la réponse n'est pas oui, la branche reste locale : les
   corrections demandées s'y ajoutent, puis on montre de nouveau et on redemande.
4. **Tout vérifier, après ce oui** : `python scripts/verify.py`, la commande que
   lance la CI (mêmes contrôles, mêmes options), dans Coder :
   `projet run ".venv/bin/python scripts/verify.py --skip security --skip lint-workflows"`
   (plus `--skip integration` sans Postgres ou sans Redis). L'espace n'a pas Docker : les deux
   étapes qui en ont besoin passent sur le PC si Docker Desktop tourne, sinon le
   dire. Tout doit être vert ; chaque étape `NOT RUN` du résumé est signalée.
   Puis la mutation des lignes changées, dans Coder (`python scripts/mutate_diff.py`
   et `npm run mutate:diff` dans `frontend/`) : chaque survivant est tué par un
   test ou, s'il est équivalent, justifié dans le code (`# equivalent mutant:
   <raison>`, `// Stryker disable next-line <Mutator>: <raison>`, voir
   docs/TESTING.md) ; seul un survivant non justifié fait échouer. Si un
   correctif change ce qui a été montré, on remontre et on redemande.
5. **Ouvrir** la PR vers `main` une fois tout vert (`gh api repos/WardenPro/arpent/pulls`) :
   titre court, description qui dit le quoi, le pourquoi et ce qui a été vérifié.
   Le oui de l'étape 3 vaut accord pour la suite : pousser les corrections, fusionner.
6. **Suivre** : s'abonner à l'activité de la PR (`subscribe_pr_activity`), lire
   chaque échec de CI et chaque commentaire, corriger par de nouveaux commits sur
   la branche. Jamais de test désactivé ou sauté pour obtenir du vert, jamais de
   commit vide pour relancer la CI.
7. **Fusionner** soi-même dès que tous les contrôles requis passent : *squash*
   via `gh api -X PUT repos/WardenPro/arpent/pulls/<n>/merge -f merge_method=squash`
   (ou l'auto-merge `.../pulls/<n>/ccr/auto_merge`), puis repartir de `main` à jour
   pour la PR suivante.
8. **Signaler** au propriétaire ce qui a été fusionné, et s'arrêter pour lui
   demander quand une décision lui revient (changement de périmètre, coût,
   secret manquant, CI rouge sans correctif évident).

Contrôles requis sur `main` (noms des jobs de `.github/workflows/ci.yml`) : lint
Python, tests Python 3.11/3.12/3.13, front, intégration Postgres, E2E, wheel +
smoke, audits de sécurité, lint des workflows. Chacun de ces jobs prépare sa
machine puis lance `python scripts/verify.py <son id>` ; `STEPS` dans
`scripts/verify.py` en tient la liste, et `tests/test_verify.py` la garde alignée
sur `ci.yml`. Renommer un job impose de mettre à jour la protection de branche et
`STEPS` dans la même PR.

## Front : des maquettes pour toute modification, obligatoires

Absolument toute modification du front se montre au propriétaire en maquettes
avant de demander l'accord pour la PR (étape 3 du flux de travail) : un écran, un
composant, un texte, une couleur, un espacement, une icône, un état vide ou
d'erreur, la version téléphone… La taille du changement n'est jamais une excuse.

- **Des maquettes des deux versions**, avant et après, rendues avec les vrais
  composants et les données de la démo. Elles s'ajoutent à l'URL de « Fin de
  tâche », et la remplacent quand elle est impossible (Claude Code sur le web).
- **La vue affichée par défaut est celle du bien** : une vente ouvre sur les
  ventes et le prix au m², une location sur les loyers.

## Un problème vu est un problème traité

Aucun problème connu n'est laissé de côté. Dès qu'un problème est détecté,
même hors du sujet de la tâche (un bug, un test instable, un rendu fautif, une
doc fausse, un contrôle qui ne peut pas tourner), un sous-agent est envoyé le
résoudre sans attendre, pendant que la tâche continue.

- **Tout de suite** : le sous-agent part à la détection, pas en fin de tâche.
  « Vu en passant, pas touché » n'est pas une issue.
- **Un problème, un sous-agent**, avec un brief qui tient seul : ce qui a été
  vu, où, comment le reproduire, ce que « résolu » veut dire. Il suit les
  mêmes consignes que la session (ce fichier, tests, mutation).
- **Dans la PR en cours** quand le correctif touche les mêmes écrans ou les
  mêmes fichiers ; sinon sur sa propre branche `claude/<sujet>`, avec sa PR,
  selon le flux de travail ci-dessus.
- **Seul un blocage réel arrête** : une décision qui revient au propriétaire
  (périmètre, coût, secret, accès refusé). Le dire aussitôt, avec ce qu'il
  faut pour débloquer ; le problème reste ouvert et nommé, jamais oublié.
- **Le message de fin de tâche liste** chaque problème rencontré et son état :
  résolu (où), en cours (par quel sous-agent), ou bloqué (par quoi).

## Fin de tâche : une URL pour voir le changement

Quand une tâche change ce que le site montre ou ce qu'il fait (un écran, un
composant, un style, une réponse de l'API ou de l'assistant, une alerte…), le
dernier message à l'utilisateur donne une URL cliquable où le voir, servie par
le code de la tâche.

- **Elle mène à l'écran concerné** (`/annonces/<id>`, la carte sur la bonne
  commune…), pas à l'accueil. Une ligne dit quoi faire pour voir le changement
  (cliquer sur…, demander à l'assistant…).
- **Elle s'ouvre sans connexion** : la démo se lance avec `--auto-login`
  (`serve.sh demo` le passe ; lancée à la main :
  `.venv/bin/python e2e/server.py --port 8020 --auto-login`), qui connecte
  d'office au compte d'administration de démo. Pour le dev seulement : jamais
  sur le site réel, ni sur le serveur des tests E2E.
- **Elle sert la démo** (`e2e/server.py` : monde jetable, sans clé ni réseau),
  compilée depuis le dossier ou le worktree de la tâche, jamais un serveur
  qu'une autre session a laissé tourner. Le site réel (`serve.sh site`, qui lit
  `.env`) seulement si l'utilisateur le demande.
- **Elle est vérifiée avant d'être donnée** : elle répond depuis le PC et, si un
  navigateur est à portée (panneau navigateur, Playwright), la page montre bien
  le changement, sans passer par la page de connexion. Une URL non vérifiée ne
  se donne pas.
- **Pas d'URL** quand rien ne se voit dans le site (docs, CI, tests seuls,
  refactor sans effet, outil MCP que le site n'appelle pas). Quand elle est
  impossible (Claude Code sur le web, Coder en panne) : le dire en une ligne, et
  donner la commande du [README](README.md#démarrer) pour lancer la démo.

Le port : de 8020 à 8039. 8010 est celui des tests E2E dans Coder, et 8000,
8003 et 8010 sont souvent déjà transférés sur le PC. `serve.sh` refuse un port
déjà pris : prendre le suivant.

**Depuis le PC**, dans le dossier de la tâche (`8020` : le port choisi) :

1. Si la copie Coder n'a pas encore ses dépendances :

   ```powershell
   projet run "python3 -m venv .venv && .venv/bin/pip install -q -e .[dev] && cd frontend && npm ci"
   ```

2. Compiler le site et (re)lancer la démo, qui survit à la commande :

   ```powershell
   projet run "cd frontend && npm run build && cd .. && bash .devcontainer/serve.sh stop && ARPENT_DEMO_PORT=8020 bash .devcontainer/serve.sh demo"
   ```

3. Remplacer le tunnel de ce port : celui d'avant ne répond plus si l'espace a
   redémarré. Arrêter l'ancien, puis ouvrir le nouveau, détaché pour qu'il
   survive à la session :

   ```powershell
   Get-CimInstance Win32_Process -Filter "Name='coder.exe'" | Where-Object { $_.CommandLine -like '*port-forward arpent --tcp 8020:8020*' } | ForEach-Object { Stop-Process -Id $_.ProcessId }
   ```

   ```powershell
   Start-Process coder -ArgumentList 'port-forward','arpent','--tcp','8020:8020' -WindowStyle Hidden
   ```

4. Vérifier, puis donner `http://127.0.0.1:8020/<écran>` :

   ```powershell
   curl.exe -fsS -m 10 http://127.0.0.1:8020/healthz
   ```

**Depuis un espace Coder** (`CODER_WORKSPACE_NAME` défini) : les étapes 1 et 2
dans le dossier de la tâche, sans `projet run`, puis `curl` sur le port dans
l'espace. Donner l'URL avec la commande du tunnel à lancer sur le PC, où
`<espace>` est la valeur de `CODER_WORKSPACE_NAME` :
`coder port-forward <espace> --tcp 8020:8020`.

La démo et le tunnel restent en marche jusqu'à la réponse de l'utilisateur. Un
redémarrage de l'espace arrête la démo : refaire les étapes 2 à 4. Si la
réponse demande des corrections, refaire les étapes 2 à 4 après elles et
redonner l'URL.

**Nettoyer, dès le oui à la PR** (étape 3 du flux de travail) : la démo et le
tunnel ne servent plus.

- Depuis le PC, arrêter la démo dans la copie de la tâche, puis le tunnel
  (la commande d'arrêt de l'étape 3) :

  ```powershell
  projet run "bash .devcontainer/serve.sh stop"
  ```

- Depuis un espace Coder : `bash .devcontainer/serve.sh stop` dans le dossier
  de la tâche, et dire à l'utilisateur qu'il peut fermer son tunnel.

Le dire en une ligne dans le message qui annonce la PR.
