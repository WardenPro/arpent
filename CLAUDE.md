# Arpent — MCP scraper immobilier & auto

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
`h3` et `sqlite` (voir `arpent/duckdb_ext.py`). Les tests qui en dépendent se
skippent d'eux-mêmes ; pour les exécuter, exporte `ARPENT_DUCKDB_EXTENSION_REPO` vers un
miroir local.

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
2. **Vérifier** : ruff, mypy, bandit, pytest + couverture, et côté front
   format/lint/typecheck/coverage/build + Playwright, tous verts en local ;
   puis la mutation des lignes changées, dans Coder (`python scripts/mutate_diff.py`
   et `npm run mutate:diff` dans `frontend/`) : chaque survivant est tué par un
   test ou justifié comme équivalent dans la PR.
3. **Montrer, puis demander** : le message de fin de tâche montre le changement
   (l'URL où le voir quand le site change, voir « Fin de tâche » ; sinon ce que
   fait le diff) et pose une seule question : ouvrir la PR ? Dans l'app de
   bureau, c'est la question du bilan de fin de tour, avec un bouton « Ouvre la
   PR ». Tant que la réponse n'est pas oui, la branche reste locale : les
   corrections demandées s'y ajoutent, puis on montre de nouveau et on redemande.
4. **Ouvrir** la PR vers `main` après ce oui (`gh api repos/WardenPro/arpent/pulls`) :
   titre court, description qui dit le quoi, le pourquoi et ce qui a été vérifié.
   Ce oui vaut accord pour la suite : pousser les corrections, fusionner.
5. **Suivre** : s'abonner à l'activité de la PR (`subscribe_pr_activity`), lire
   chaque échec de CI et chaque commentaire, corriger par de nouveaux commits sur
   la branche. Jamais de test désactivé ou sauté pour obtenir du vert, jamais de
   commit vide pour relancer la CI.
6. **Fusionner** soi-même dès que tous les contrôles requis passent : *squash*
   via `gh api -X PUT repos/WardenPro/arpent/pulls/<n>/merge -f merge_method=squash`
   (ou l'auto-merge `.../pulls/<n>/ccr/auto_merge`), puis repartir de `main` à jour
   pour la PR suivante.
7. **Signaler** au propriétaire ce qui a été fusionné, et s'arrêter pour lui
   demander quand une décision lui revient (changement de périmètre, coût,
   secret manquant, CI rouge sans correctif évident).

Contrôles requis sur `main` (noms des jobs de `.github/workflows/ci.yml`) : lint
Python, tests Python 3.11/3.12/3.13, front, intégration Postgres, E2E, wheel +
smoke, audits de sécurité, lint des workflows. Renommer un job impose de mettre
à jour la protection de branche dans la même PR.
