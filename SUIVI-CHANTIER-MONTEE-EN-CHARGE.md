# Chantier « montée en charge » : note de reprise

État au 29 décembre 2026, au moment d'une coupure pour limite d'usage. Cette note
suffit pour reprendre sans la conversation d'origine. Elle vit sur la branche
`claude/vigilant-meitner-5p4ui4` seulement : elle ne se fusionne pas.

## Mise à jour du 30 décembre 2026, 21 h 45 UTC (prime sur tout le reste de la note)

**`main` est à `e2a91e2`, contrôles verts.** Les cinq PR sont fusionnées : #251 (mention
des ventes non analysées), #252 (contraste), #254 (tests instables), #250 (liste triée par
décote plus rapide), #253 (verrou rendu pendant l'attente). **Aucune PR de la session n'est
ouverte, aucun agent ne tourne, aucune vérification n'est programmée.** Restent ouvertes
les PR Dependabot #227 à #235 et #241, non touchées.

Reste à faire, quand le propriétaire le demande : mettre `main` en production (skill
`maj-prod`), seul moyen pour que les correctifs SQLite (#248, #253) y arrivent ; chercher
alors d'éventuels fichiers de sauvegarde `.SUSPECT`.

Notés, non traités : la migration au premier démarrage après une mise en production
bloque encore la carte du processus (~4 s pour 100 000 annonces) ; sur une machine
surchargée, l'outil de mutation peut compter un test lent comme une détection ; avec
Python 3.11, 42 marques non latines sont repliées différemment par Python et DuckDB ;
`/legacy` en 320 px : la recherche couvre les boutons de zoom.

## Mise à jour du 30 décembre 2026, 18 h 40 UTC (dépassée par celle de 21 h 45)

Le propriétaire a dit **oui aux cinq PR** ; elles sont ouvertes, la session y est abonnée,
et ce oui vaut pour pousser les correctifs et fusionner en squash dès que tout est vert.

| PR | Branche | Tête poussée | Sujet |
|---|---|---|---|
| #250 | `claude/annonces-notees-lentes` | `8865ccf` | liste triée par décote plus rapide |
| #251 | `claude/ventes-non-lues-mention` | `06057f4` | mention des ventes pas encore analysées |
| #252 | `claude/contraste-pastilles-theme-clair` | `227ab2d` | contraste des textes de couleur |
| #253 | `claude/verrou-lache-entre-essais` | `07b28aa` | verrou rendu pendant l'attente d'un autre programme |
| #254 | `claude/tests-instables-sous-charge` | `26d40ab` | trois tests instables sous charge |

Après chaque fusion, raccorder les autres à `main` par une fusion (jamais de rebase).
Conflit probable : `arpent/store.py` entre #251 et #253 (`read_sales`). Descriptions des
PR dans le scratchpad `pr/` (`lente.md`, `mention.md`, `contraste.md`, `verrou2.md`,
`instables.md`). `verify.py` complet et la mutation locale n'ont pas été lancés : la CI tranche.

## Mise à jour du 30 décembre 2026, 17 h 20 UTC (dépassée par celle de 18 h 40 pour les PR)

**`main` est à `bf0446c`** : la PR #239 (communes : ligatures, libellés lus par DuckDB,
même repli des caractères en Python et en SQL) est fusionnée. **Aucune PR ouverte.**
Rien n'est poussé des branches ci-dessous : chacune attend le oui du propriétaire.

| Branche locale | Worktree (`.claude/worktrees/…`) | HEAD | État |
|---|---|---|---|
| `claude/annonces-notees-lentes` | `agent-a9324a67817f3627f` | `8865ccf` (main fusionné) | relue, vérifiée (426 tests, lint) ; question posée « j'ouvre la PR ? », sans réponse |
| `claude/ventes-non-lues-mention` | `agent-a3cc6757ff6f2b0c7` | `06057f4` (main fusionné) | relue, vérifiée (395 tests Python, 456 vitest, sabotages rouges) ; maquettes dans le scratchpad `maquettes-non-lues/` ; à montrer puis demander |
| `claude/contraste-pastilles-theme-clair` | `agent-a7508ec092fbd0754` | `227ab2d` (main fusionné) | vert, orange et rouge de texte en thème clair, lien « Ouvrir » ; maquettes dans `maquettes-contraste/` ; à montrer puis demander |
| `claude/verrou-lache-entre-essais` | `agent-a150a1c2c074ccab9` | `07b28aa` (main fusionné) | relue, vérifiée à 18 h 20 UTC (375 tests, lint, harnais avec écrivain étranger : aucune écriture perdue, sabotage : 19 échecs) ; attente au pire 19,8 s → < 0,1 s d'après l'agent ; à montrer puis demander |
| `claude/tests-instables-sous-charge` | `agent-a11958eea9ee31630` | `26d40ab` (main fusionné) | relue, vérifiée à 18 h 20 UTC (571 tests, vitest carte 35, sabotages rouges) : limite de 60 s réservée aux mutants, profil Hypothesis sans limite de temps hors CI, `data-zoom` écrit à l'arrêt de la caméra ; à montrer puis demander |

Leçon de la PR #239 : la CI teste Python 3.11, 3.12 et 3.13, dont les tables Unicode
diffèrent (14, 15, 15.1) ; un test qui parcourt « tout Unicode » doit s'en tenir aux
caractères que l'interpréteur connaît. Un environnement 3.11 se monte avec
`python3.11 -m venv` pour rejouer un échec propre à cette version.

Blocage non reproduit (enquête close sans changement de code, pas de branche) : un
pytest est resté bloqué 19 min dans `tests/test_web.py`, au `LOAD` de l'extension
SQLite de DuckDB (`tests/h3_shim.py`), machine très chargée. 28 passes parallèles et
1 731 chargements n'ont rien bloqué. **Si cela revient, avant de tuer le processus** :
`gdb -batch -p <PID> -ex 'thread apply all bt'`, deux fois à une minute d'écart (la pile
de faulthandler ne montre que Python). Hypothèses : interblocage dans DuckDB pendant
`LOAD` ; téléchargement automatique de l'extension resté sans réponse ; simple lenteur.

Corrigé depuis sur `claude/tests-instables-sous-charge` : le test E2E « map view: pins answer the keyboard »
(`explorer.spec.ts`) a échoué une fois sous forte charge puis réussi à la relance.

## Mise à jour du 30 décembre 2026, 14 h 10 UTC (dépassée par celle de 17 h 20 pour les PR et les branches)

**`main` est à `7da259c`.** Fusionnées depuis 12 h 45 : WardenPro/arpent#245
(`/legacy` sans MapLibre, `64d0627`), #246 (viagers hors des médianes, `7399ec1`),
#247 (`/legacy` sur téléphone, `94c1fd8`), #248 (**verrou des deux bibliothèques
SQLite**, `c0ff194`), #249 (garde-fous de `mutate_diff.py`, `7da259c`). Le
propriétaire a dit « oui » aux trois dernières vers 13 h 10–13 h 30 UTC.

**Depuis #249, une justification `# equivalent mutant:` ne couvre qu'un endroit de
sa ligne** ; pour plusieurs, écrire `# equivalent mutant (N): raison`. Essai réel
fait après coup : une ligne à deux chaînes compte trois endroits (la valeur entière
remplacée par `None` en est un).

| PR / branche | État |
|---|---|
| WardenPro/arpent#239 `claude/communes-ligatures` | seule PR ouverte ; l'agent raccorde à `c0ff194` (verrou) puis rend son rapport, sans mutation locale ; **relire et rejouer le SIGBUS avant tout push** ; la CI dira les survivants |
| `claude/verrou-lache-entre-essais` (locale) | suite du verrou, chez l'agent `a150a1c2c074ccab9` : pire attente de ~30 s à ~0,1 s ; montrer puis demander |
| `claude/ventes-non-lues-mention` (locale) | chez son agent, code en cours, maquettes dans le scratchpad ; relire, montrer avant/après, demander |
| `claude/annonces-notees-lentes` (locale) | mesure, chez son agent |
| ClickHouse, voie A, `attente/modeles-voitures-depart` | en réserve / mise de côté, inchangé |

**À dire au propriétaire s'il déploie :** le correctif SQLite n'est en production
qu'après un déploiement de `main` (skill `maj-prod`) ; regarder aussi les fichiers
`.SUSPECT` des sauvegardes.

## Mise à jour du 30 décembre 2026, 12 h 45 UTC (dépassée par celle de 14 h 10 pour les PR)

**Décisions du propriétaire (message « oui à tout… ») :** oui aux PR ventes
comparables, viagers dans `listings_gap`/`listings_stats`, cartes non chargées,
`/legacy` ; oui au verrou SQLite sur le principe ; **l'auto est hors périmètre**
(règle d'or en tête de `CLAUDE.md`, fusionnée) ; réparer l'affichage téléphone de
`/legacy` ; faire la mention à l'écran quand les ventes ne sont pas encore lues.

**`main` est à `06afb46`.** Fusionnées depuis la mise à jour précédente :
WardenPro/arpent#236 (test du chat), #237 (mots-clés), #238 (tri DVF), #240 (clé de
modèle des voitures), #242 (ventes comparables, `9b325d6`), #243 (règle d'or,
`6b4c5f1`), #244 (cartes non chargées, `06afb46`).

| PR / branche | Tête | État |
|---|---|---|
| WardenPro/arpent#245 `claude/legacy-carte-hors-ligne` | `adddb1c` | CI en cours après un correctif (`typeof maplibregl`, 2 tests dans `frontend/scripts/legacy.test.mjs`) ; à fusionner dès le vert |
| WardenPro/arpent#246 `claude/gap-ventes-speciales` | `05a7f00` | ouverte, CI en cours ; à fusionner dès le vert, mutation comprise |
| WardenPro/arpent#239 `claude/communes-ligatures` | GitHub `ae4507e`, local plus avancé | l'agent raccorde à `main` ; **relire et rejouer sa reproduction du SIGBUS avant tout push** |
| `claude/sqlite-une-seule-bibliotheque` (locale) | `84629d7` | relue, vérifiée, raccordée à `6b4c5f1` ; **attend le oui du propriétaire pour la PR** ; ensuite une PR de suite : lâcher le verrou entre deux essais d'écriture |
| `claude/legacy-panneau-telephone` (locale) | `f43fde0` | relue ; maquettes envoyées ; **attend le oui pour la PR** (part de #245, à ouvrir après sa fusion) |
| `claude/ventes-non-lues-mention` (locale) | — | chez son agent, bloqué sur une demande de permission dans l'app ; maquettes puis question |
| `claude/annonces-notees-lentes`, `claude/mutation-garde-fous` (locales) | — | chez leurs agents |
| `attente/modeles-voitures-depart` (réf. locale `9605f44`) | — | mise de côté : auto, ne pas pousser |
| ClickHouse, `claude/vente-comparable-espaces` (voie A) | GitHub | en réserve |

**Le défaut des deux bibliothèques SQLite est dans `main` et en production** tant
que la branche du verrou n'est pas fusionnée : ne pas déployer sans en parler.

**Leçon de #245 :** toute branche qui touche `arpent/web/static/` passe la suite
vitest complète avant d'être rendue (`frontend/scripts/legacy.test.mjs` charge ces
scripts hors navigateur).

**Reste visible, noté :** sur un écran de 320 px, la recherche de `/legacy`
recouvre les boutons de zoom (c'était déjà le cas) ; annonces SeLoger déjà en base
avec un type vide (réparées à la prochaine lecture).

## Mise à jour du 29 décembre 2026, 20 h 50 UTC (dépassée par celle du 30 décembre)

**Les sept PR du « go pr » sont fusionnées.** `main` est à `9787bcd` : la PR Redis
(WardenPro/arpent#222, `1abd18a`) puis celle des curseurs DuckDB (WardenPro/arpent#225,
`9787bcd`) sont entrées, tous contrôles verts, mutation comprise. Plus aucune PR n'est
ouverte ; plus aucun rappel programmé.

Il reste les branches sans PR du tableau ci-dessous (section de 18 h 20), toutes relues,
toutes en attente du oui du propriétaire. Depuis les deux dernières fusions, elles ont
des conflits avec `main`, confiés aux agents (fusion de `main`, jamais de rebase) :

| Branche | Conflit avec `main` | État |
|---|---|---|
| `claude/communes-ligatures` (`780ea23`, GitHub) | `arpent/duck.py` | agent relancé |
| `claude/dvf-tables-rangees` (`805e076`, GitHub) | `tests/test_insee.py` | agent relancé |
| `claude/voitures-cle-modele` (`8821927`, locale) | `arpent/duck.py` | agent relancé |
| `claude/chat-test-double-envoi-stable` (`8c9c12e`, locale) | `tests/test_api_paywall.py` | agent bloqué sur une demande de permission dans l'app |
| `claude/mots-cles-meme-repli` (`e59cdb4`, locale) | aucun | prête |
| `claude/vente-comparable-espaces` (`6ea8355`, GitHub) | `tests/test_sale_read.py` | attend le choix A ou B |

**Mise à jour de 22 h UTC.** Les quatre raccords avec `main` (`9787bcd`) sont faits et
relus par la session : communes `ae4507e` (GitHub ; le raccord a révélé et corrigé une
lecture des noms de commune sur une seconde connexion au fichier DVF, qui gardait les
anciens noms après un remplacement du fichier), tri DVF `45300c0` (GitHub), voitures
`2ac9470` (locale), test du chat `e3256e5` (locale, complément fini). Aucune de ces
branches n'a plus de conflit avec `main`. Plus aucun agent ne tourne.

**30 décembre, après redémarrage de la machine, état.** Fusionnée aussi :
WardenPro/arpent#240 (voitures, `9ee4eef`). `main` est à `9ee4eef`. Seule #239 reste ouverte.

Branches locales (aucune poussée ; worktrees sous `.claude/worktrees/`) :

| Branche | Worktree | HEAD | État |
|---|---|---|---|
| `claude/communes-ligatures` (#239) | `agent-ab65745e50a580538` | `c08838c` local, `ae4507e` sur GitHub | plantage corrigé en local (`596c113`), `main` fusionné ; reste reproduction, mutation, rapport ; je relis avant tout push |
| `claude/sqlite-une-seule-bibliotheque` | `agent-a150a1c2c074ccab9` | `0b06f8a` | **défaut grave de `main`** : deux SQLite sur `listings.db` dans un processus → SIGBUS et fichier illisible (rejoué par moi : 3/3 sans correctif, 0/3 avec). Correctif : verrou `arpent/dblock.py`. Reste : chemins à double côté, processus de test mort, pire cas d'attente. Accord du propriétaire sur le coût demandé |
| `claude/vente-comparable-marque` | `agent-a682b80c6e9e8abd3` | `056c2ba` | relue, raccordée à `main`, montrée ; un dernier départage en cours ; attend le oui |
| `claude/gap-ventes-speciales` | `agent-a828cfdd8fe62dab7` | `f268d3e` | relue, raccordée à `main`, montrée ; attend le oui |
| `claude/front-prechargement-css` | `agent-a95993a47096fe118` | `fd9da70` | relue, montrée ; attend le oui ; à raccorder à `main` |
| `claude/legacy-carte-hors-ligne` | même worktree | `68ab2b1` | relue, montrée ; attend le oui |
| `claude/mutation-garde-fous` | `agent-a96db087eeb598a48` | `9787bcd` | agent relancé après le redémarrage, rien de commité |
| `claude/annonces-notees-lentes` | (agent lancé) | — | mesure de la requête des annonces notées |

Décisions demandées au propriétaire, sans réponse à ce jour : les quatre PR ci-dessus ;
le principe du verrou SQLite et son coût ; un seuil pour les voitures à prix symbolique ;
la mise en page téléphone de `/legacy` ; une mention à l'écran pour les ventes non lues.
Recommandé au propriétaire : chercher des `.SUSPECT` dans les sauvegardes de production.

**30 décembre, 4 h UTC, état.** Fusionnée : WardenPro/arpent#238 (tri DVF, `2099bee`).
`main` est à `2099bee`.

- **#240 voitures** : verte en CI sur `9e1cf17`, mais **ne pas fusionner** : l'agent a
  retiré la garde `"FALSE"` de `duck.spelled` au profit de `IN ()`, que DuckDB 1.1.1
  refuse (erreur de syntaxe ; le projet autorise `duckdb>=1.1`). Remise de la garde et
  raccord à `main` demandés à l'agent.
- **#239 communes** : cause du `Bus error` établie par l'agent (connexion `sqlite3` gardée
  par `town_labels` + SQLite de DuckDB dans le même processus), correctif local `596c113`
  à relire ; raccord à `main` et mutation en cours. Rien poussé.
- **Défaut de `main`, séparé** : écritures du magasin pendant une lecture DuckDB de `lbc`
  dans un même processus → SIGBUS (3/3 en 10 s selon l'agent des communes, base saine sur
  disque). Agent sur `claude/sqlite-une-seule-bibliotheque` : gravité, processus exposés,
  remèdes chiffrés. Scripts dans le scratchpad `bus/` (perdus au recyclage).
- **Vente comparable, voie B** (`claude/vente-comparable-marque`, locale, 5 commits,
  `05faf24`) : relue et sabotée par moi, montrée au propriétaire, en attente du oui. Un
  complément en cours (deux limites sans départage). Devra fusionner `main` avant PR.
- **`listings_stats` / `listings_gap`** sans la règle des ventes spéciales : agent sur
  `claude/gap-ventes-speciales`.
- **Front** : toujours en attente du oui pour `claude/front-prechargement-css` et
  `claude/legacy-carte-hors-ligne`.
- **À faire quand la machine est calme** : mesurer la requête des annonces notées (> 3 s
  pour ~1 500 annonces), maintenant que le tri DVF est dans `main`.

**30 décembre, 1 h 30 UTC, état.** Fusionnées : WardenPro/arpent#236 (test du chat,
`b9e2c9f`) et WardenPro/arpent#237 (mots-clés, `831cfa4`). `main` est à `831cfa4`.

- **#238 tri DVF** : bandit corrigé (`a8d5eb1`) ; 13 survivants de mutation, l'agent a un
  commit local `717980d` à relire puis pousser.
- **#239 communes** : **bloquée**. En CI, le serveur de démo est mort en `Bus error (core
  dumped)` pendant l'E2E, juste après `search_cache(city=…)`. Piste non prouvée : deux
  bibliothèques SQLite (Python et l'extension `sqlite_scanner` de DuckDB) sur le même
  `listings.db` en WAL dans un processus, et la connexion Python gardée ouverte par
  `duck.town_labels`. L'agent doit reproduire, dire si `main` est touché, corriger, tester.
  Puis ses survivants de mutation (six lots rouges). Aussi : deux tables « écrire un
  caractère en toutes lettres » (`text.SPELLED` de `main`, `_SPELLED` de `duck.py`).
- **#240 voitures** : 12 survivants et un lot à relancer ; agent en cours.
- **Vente comparable, voie B** : branche locale `claude/vente-comparable-marque`, agent en
  cours ; à relire et à montrer avant PR.
- **Front, deux branches locales relues, montrées, en attente du oui** :
  `claude/front-prechargement-css` (`fd9da70`, une carte dont le code ne charge pas
  n'efface plus la page) et `claude/legacy-carte-hors-ligne` (`68ab2b1`, l'ancienne carte
  `/legacy` sans sa bibliothèque externe ; plus un trou dans deux tests du front). Les deux
  sont dans le worktree `agent-a95993a47096fe118`. Maquettes dans le scratchpad
  (`maquettes-prechargement/`, `maquettes-legacy/`), perdues au recyclage.
- **Garde-fous de `mutate_diff`** (`claude/mutation-garde-fous`) : agent bloqué sur une
  demande de permission que seul le propriétaire peut accorder ; rien de fait.
- Décision demandée au propriétaire : réparer ou non la mise en page téléphone de
  `/legacy` (boutons sur l'en-tête du panneau), page vouée au retrait.
- La machine est très chargée quand plusieurs agents lancent la mutation (charge 48 à
  1 h 25) : préférer `--max-children 2` et les lots de la CI.

**30 décembre, 0 h 30 UTC : le propriétaire a dit « ok go » aux six décisions** (cinq PR,
et la voie B pour la vente comparable). PR ouvertes, toutes suivies par la session ;
ordre de fusion prévu : chat, mots-clés, tri DVF, communes, voitures. La mutation des
lignes changées est laissée aux lots de la CI (machine de 4 cœurs) ; chaque survivant
est tué ou justifié avant la fusion. Le dossier `sauvegarde/` est supprimé : les trois
branches locales sont sur GitHub.

| PR | Branche | Tête à l'ouverture |
|---|---|---|
| WardenPro/arpent#236 | `claude/chat-test-double-envoi-stable` | `e3256e5` |
| WardenPro/arpent#237 | `claude/mots-cles-meme-repli` | `e59cdb4` |
| WardenPro/arpent#238 | `claude/dvf-tables-rangees` | `45300c0` |
| WardenPro/arpent#239 | `claude/communes-ligatures` | `ae4507e` |
| WardenPro/arpent#240 | `claude/voitures-cle-modele` | `2ac9470` |

Vente comparable, voie B : à écrire sur une branche neuve partie de `main` (la branche
`claude/vente-comparable-espaces` garde la voie A, pour mémoire), puis à relire et à
montrer au propriétaire avant sa PR.

**Revérification complète du 30 décembre, vers 0 h UTC** (demandée par le propriétaire).
Suite Python entière (4 processus), `ruff check .` et `mypy arpent` sur chaque arbre :

| Arbre | Tests | Lint, types |
|---|---|---|
| `main` `9787bcd` | 6125 réussis, 88 sautés | propres |
| test du chat `e3256e5` | 6125 réussis, 88 sautés | propres |
| communes `ae4507e` | 6361 réussis, 88 sautés | propres |
| tri DVF `45300c0` | 6177 réussis, 88 sautés | propres |
| voitures `2ac9470` | 6179 réussis, 1 échec (voir dessous), 88 sautés | propres |
| mots-clés `e59cdb4` fusionnée avec `main` | 6157 réussis, 88 sautés | propres |
| vente comparable `6ea8355` (ancienne base) | 5654 réussis, 4 sautés | propres |

L'échec sur voitures est `tests/test_sale_read.py::test_any_ads_get_the_answers_of_before` :
un contre-exemple aléatoire gardé dans `.hypothesis/` de ce worktree. Rejoué sur `main`
seul, il échoue de même ; avec le profil de la CI, le fichier passe sur la branche. C'est le
défaut connu de `main` (lecture des ventes en Python contre SQL), celui de la décision A/B.
Le test instable du chat : sur `main`, une seconde requête en retard de 6 s donne
`[200, 200] == [200, 409]` (le message vu en CI) ; sur la branche, le test passe.
Non relancés ici : front, E2E, Postgres, vrai Redis, mutation des branches (étape 4, après le oui).

À savoir sur `main` : `tests/test_chat_detached.py::test_two_messages_sent_at_once_get_one_answer_and_one_refusal`
peut échouer à tort sur une machine lente (vu sur #220 et #222) tant que
`claude/chat-test-double-envoi-stable` n'est pas fusionnée.

## Mise à jour du 29 décembre 2026, 18 h 20 UTC (état des branches ; dépassée par celle de 20 h 50 pour les PR)

`main` est à `1abd18a` (19 h 17 UTC). Six des sept PR sont fusionnées : la PR Redis
(WardenPro/arpent#222) l'a été à 19 h 17, ses 23 contrôles verts, six lots de mutation
compris. Il reste la PR des curseurs. Les lignes du tableau ci-dessous sur #222 sont
dépassées.

| PR | Branche | État |
|---|---|---|
| WardenPro/arpent#223, #224, #226, #221, #220 | journaux, avertissement, image DVF, chat, recherche | **fusionnées** |
| WardenPro/arpent#222 | `claude/api-multi-processus-redis` (`f53f802` sur GitHub) | relue et rejouée par la session ; fusionnable avec `main` ; contrôles requis en cours ; les six lots de mutation tournent enfin et sortent des survivants (`metrics.Metrics._later`, `relay.Writer._drain`, `relay.Remote.events`…) que l'agent traite en un seul push |
| WardenPro/arpent#225 | `claude/duckdb-curseurs` (`7d1d61e` sur GitHub) | survivants et mutants bloquants traités, relus par la session ; rouge en CI parce que `tests/test_duck.py::test_only_the_owner_and_the_builder_open_a_duckdb_file` compte le `duckdb.connect()` en mémoire de `arpent/wordindex.py` arrivé par `main` : l'agent fusionne `main` et resserre le test sur l'ouverture d'un fichier |

Branches sans PR. Chacune a été relue par la session ; la question « ouvrir la PR ? »
est posée au propriétaire et **aucune réponse n'est arrivée**. Les branches marquées
« locale » ne sont pas sur GitHub : elles disparaissent avec le conteneur.

| Branche | HEAD | Où | État |
|---|---|---|---|
| `claude/dvf-tables-rangees` | `805e076` | GitHub | prête : tri + un seul nom par commune ; `main` fusionné ; 130 tests verts, 7 rouges et 3 en erreur sur l'ancien code ; contrôle indépendant sur 14 ordres de lignes |
| `claude/communes-ligatures` | `780ea23` | GitHub | prête : six points traités ; 390 tests verts, 35 rouges sur le code de `12e6c20` ; 0 écart sur 200 000 libellés tirés au hasard ; `main` pas encore fusionné (sans conflit) |
| `claude/mots-cles-meme-repli` | `e59cdb4` | **locale** (`.claude/worktrees/agent-a78292c1b6255b195`) | prête : un seul repli pour l'index, le motif, le surlignage et l'extrait ; 238 tests verts, 11 cas rouges sur `main` ; surcoût du motif SQL +8 à +19 % mesuré par la session ; « 45m » ne trouve plus « 45m² » |
| `claude/chat-test-double-envoi-stable` | `8c9c12e` | **locale** (`agent-a4b03ff6d49772eba`) | test instable de `main` corrigé et vérifié ; dernier complément en cours (suppression d'une conversation, `pool.close`) ; depuis la fusion de #222, conflit avec `main` dans `tests/test_api_paywall.py` (garder les tests des deux côtés) ; ce test instable a fait échouer à tort #220 puis #222 |
| `claude/voitures-cle-modele` | `8821927` | **locale** (`.claude/worktrees/voitures-cle-modele`) | prête : une seule règle par champ (marque, modèle, carburant, boîte, carrosserie) pour le site, la recherche et le cache ; 173 tests verts, 8 rouges avec l'ancien `freshness.py` ; graphies gardées 30 s en mémoire |
| `claude/vente-comparable-espaces` | `6ea8355` | GitHub | relue ; en attente du choix du propriétaire : A (traduction exacte en SQL, ~750 lignes) ou B (recommandé : une vente non relue n'est pas comparable tant que le magasin ne l'a pas relue) ; conflit avec `main` sur `tests/test_sale_read.py` |
| `claude/clickhouse-lot-1` | `3b307fd` | GitHub | en réserve, pas de PR |

Conflits à prévoir entre branches (régler sur celle qui entre en second, en fusionnant
`main`) : tri DVF × communes sur 7 fichiers (`coverage.py`, `insee.py`,
`property_tax.py`, `tools/map_communes.py`, `tools/price_history.py`, `web/data.py`,
`yields.py` ; dans `web/data.communes`, garder un choix déterministe du nom et le
`, code_commune` en fin de tri) ; curseurs × communes et curseurs × voitures sur
`arpent/duck.py` ; communes × voitures sur `duck.py`, `store.py`, `web/data.py` ;
tri DVF × curseurs sur `tests/test_insee.py`.

Vu, pas encore confié : la requête des annonces notées (> 3 s pour ~1 500 annonces), à
mesurer une fois le tri DVF dans `main` ; un test de `main` qui dépend du tirage
(`test_sale_read.py::test_any_ads_get_the_answers_of_before`, « vıager » avec un i sans
point), que les voies A et B de la vente comparable corrigent toutes deux.

Le disque est partagé entre agents (22 Go libres à 18 h 20) :
`/tmp/claude-0/s/216667160537/scratchpad/rangees` (12 Go, bases de mesure du tri DVF)
peut être supprimé si la place manque.

## Mise à jour du 29 décembre 2026, 15 h 10 UTC (dépassée par celle de 18 h 20 pour l'état des PR)

Le propriétaire a dit « go pr » : sept PR ont été ouvertes vers `main`, la session y
est abonnée (`subscribe_pr_activity`) et les fusionne en *squash* dès que tous les
contrôles sont verts et que chaque survivant de mutation est traité.

| PR | Branche | État |
|---|---|---|
| WardenPro/arpent#223 | `claude/journaux-url-sortantes` | **fusionnée** (`87c9631`) |
| WardenPro/arpent#224 | `claude/avertissement-vente-stocke` | **fusionnée** (`5086e7a`) |
| WardenPro/arpent#226 | `claude/image-dvf-build-h3` (nouvelle branche) | **fusionnée** (`5655564`) |
| WardenPro/arpent#220 | `claude/recherche-plein-texte` | contrôles requis verts ou en cours ; 7 mutants à traiter dans `arpent/wordindex.py` : `_read_only` mutmut_3, 6, 9 (`uri`), 7 (`timeout`), 8 (`isolation_level`) à tuer par des tests de comportement ; `lookup` mutmut_6, 7 (casse du SQL) : justification à replacer sur la ligne mutée |
| WardenPro/arpent#221 | `claude/chat-une-reponse-a-la-fois` | survivant `runs.x_enqueue__mutmut_22` tué (`cffd1b1`, vérifié rouge puis vert par la session) ; la CI retourne, le lot de mutation 2/2 reste à lire |
| WardenPro/arpent#222 | `claude/api-multi-processus-redis` | trois choses à pousser : (1) `test_redis_expires_an_entry_by_itself[realredis]` instable (Redis 7.4 de la CI : `DBSIZE` compte une clé expirée pas encore ramassée) ; (2) les six lots de mutation sortent en code 2 avant tout mutant, car `tests/env_scan.py` prend les variantes écrites par mutmut dans `mutants-diff/` pour du code du projet ; (3) fusion de `main`, conflits sur `docs/THREAT_MODEL.md` (la menace Redis prend le numéro libre suivant) et `tests/test_config_files.py` (garder les tests des deux côtés) |
| WardenPro/arpent#225 | `claude/duckdb-curseurs` | contrôles et mutation en cours, aucun échec |

Règles prises depuis :

- **Sous-agents : Sonnet 5.6, raisonnement moyen** (`model: "sonnet"`, `effort:
  "medium"`), et la session principale relit et revérifie tout leur code (chaque test
  ajouté est rejoué rouge avec la mutation appliquée à la main, puis vert).
- Après chaque fusion, revérifier chaque branche restante contre `main`
  (`git merge-tree --write-tree --name-only origin/main origin/<branche>`) ; un conflit
  se règle en fusionnant `main` dans la branche, jamais par rebase ni force-push.
- Quand chat et Redis sont tous deux dans `main` : brancher `give_back` sur le refus
  tardif de quota (voir « Points à ne pas oublier »).

Branches sans PR, en cours chez des sous-agents, à relire puis à montrer au
propriétaire avant de reposer la question de la PR : `claude/communes-ligatures`
(reste `yields.commune_rentals`, `rent_market.py`, `tools/map_communes.place`),
`claude/dvf-tables-rangees` (cœur vérifié par la session à `134ff34` : 1,5 M de lignes
triées à l'identique, 13 arrêts brutaux tous récupérés ; reste les noms de commune
reproductibles), `claude/vente-comparable-espaces` (régression de coût fixe et tests).
`claude/clickhouse-lot-1` reste en réserve.

Vérifications de la session sur les branches fusionnées ou en PR : voir les
descriptions des PR, qui disent ce qui a été vérifié et ce qui ne l'a pas été.

## À lire d'abord

1. **Décisions du propriétaire, déjà prises** :
   - **Ouvrir les PR : oui** (dit le 29). Ce oui vaut pour les branches montrées et
     vérifiées : recherche, Redis, chat, journaux, avertissement de vente, curseurs.
     Les branches pas finies ou pas encore montrées (communes, tri DVF, vente
     comparable) se relisent et se montrent d'abord, puis la question se repose.
   - **ClickHouse : en réserve.** La branche `claude/clickhouse-lot-1` reste sur
     GitHub, sans PR. Ne pas la fusionner, ne pas la supprimer.
2. **À la coupure, aucune PR n'était ouverte et rien n'était fusionné** (ce n'est
   plus vrai : voir la mise à jour ci-dessus). Tout le travail est sur GitHub, dans les
   branches du tableau ci-dessous.
3. **Où on en est** : l'étape 4 du flux de `CLAUDE.md` (vérification complète
   `scripts/verify.py`, puis mutation `scripts/mutate_diff.py`) a été lancée sur quatre
   branches et **n'a abouti sur aucune** : la machine était saturée (charge 30 à 55
   pour 4 cœurs, neuf suites en parallèle). Seul `lint-py` est allé au bout, vert
   partout. Aucun test n'a échoué sur un défaut du code.
4. **Leçon pour la reprise** : faire l'étape 4 **une branche à la fois**, sans autre
   agent qui lance des tests en même temps, et en processus détaché
   (`setsid nohup … > journal 2>&1 &`) : une commande de fond est tuée au bout de deux
   heures, et la suite Python en série prend déjà 30 à 60 minutes machine calme.

## Branches

Toutes partent de `afdd64d` (`main`, inchangé au 29). Copies de travail locales sous
`.claude/worktrees/agent-<id>`. Si la machine a été recyclée, elles sont perdues :
`git fetch origin <branche> && git worktree add <dossier> <branche>`, puis dans la
copie `python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"`.

| Branche | HEAD sur GitHub | Copie (`agent-…`) | Relue et vérifiée par la session | Étape 4 |
|---|---|---|---|---|
| `claude/recherche-plein-texte` | `683c135` | `a78292c1b6255b195` | oui | `lint-py` vert ; reste tout le reste |
| `claude/chat-une-reponse-a-la-fois` | `47df032` | `a4b03ff6d49772eba` | oui | `lint-py` vert ; reste tout le reste |
| `claude/api-multi-processus-redis` | `5a5b19a` | `a4e8cc71621ee0b4b` | oui | pas commencée |
| `claude/journaux-url-sortantes` | `e497cd1` | `a3202ac4f041a2cf3` | oui | `lint-py` vert ; reste tout le reste |
| `claude/avertissement-vente-stocke` | `3cd0f14` | `a27b03917cad4edf6` | oui | `lint-py` vert ; reste tout le reste |
| `claude/duckdb-curseurs` | `0763bfe` | `afd8418e748be3e0f` | oui | pas commencée |
| `claude/communes-ligatures` | `82ef1db` (WIP) | `ab65745e50a580538` | oui jusqu'à `6705b31` ; `fac0ffc` et `82ef1db` **non** | pas commencée ; travail inachevé |
| `claude/dvf-tables-rangees` | `134ff34` | `aa3600d598b76fa43` | **non** | pas commencée |
| `claude/vente-comparable-espaces` | `5647c46` (WIP) | `a2d130022a0da4cf0` | **non** | pas commencée ; travail inachevé |
| `claude/clickhouse-lot-1` | `3b307fd` | `a2b2256666b5fdc13` | oui | **en réserve, pas de PR** |

## Ce que chaque branche fait, en une ligne

- **recherche** : index de mots SQLite (FTS5) devant la confirmation par expression
  régulière ; 2,4 à 26 fois plus rapide sur 300 000 annonces, mêmes pages.
- **chat** : une seule réponse en cours par conversation (index unique partiel), file
  de 5 et quota non contournables par des envois simultanés (`quota.held`).
- **Redis** : limites de débit et relais du chat partagés entre processus API
  (`ARPENT_REDIS_URL`, absent = comportement inchangé) ; refus en 503 si Redis tombe.
- **journaux** : plus de secret ni de donnée personnelle dans les journaux via les URL
  (`logs.scrub`), lignes de plus de 16 000 caractères coupées (`logs.bounded`).
- **avertissement** : `scoring.sale_warning` lit la marque stockée `sale_read` au lieu
  de relire le texte ; 3 000 ventes ordinaires 148,6 ms → 1,4 ms.
- **curseurs** : un curseur DuckDB par lecture (plus de verrou global), une seule
  connexion au fichier DVF par processus (`duck.reader`), corrige `lbc already exists`.
- **communes** : communes à ligature (« œ »), clé de nom commune à Python et DuckDB,
  `dvf_named` par codes INSEE mis en cache, libellé de ville à code postal.
- **tri DVF** : tables `dvf` et `dvf_h3` rangées à la construction ; gain principal de
  débit de la carte.
- **vente comparable** : accorder `data.comparable_sql()` (RE2) avec
  `scoring.sale_warning` (Python).
- **ClickHouse** : première tranche (`ARPENT_CLICKHOUSE_URL`), dormante sans variable.

## Reprendre : la marche à suivre

Ordre de fusion prévu, **une PR à la fois**, chacune fusionnée en *squash* dès que la
CI de GitHub est verte, la suivante remise à jour sur `main` (fusion de `main` dans la
branche, jamais de force-push) :

1. recherche plein texte
2. chat
3. Redis (y raccorder `give_back`, voir « Points à ne pas oublier »)
4. journaux
5. avertissement de vente
6. curseurs DuckDB
7. puis, une fois finies, relues et montrées : tri DVF, communes, vente comparable

Pour chaque branche, dans sa copie de travail :

1. Postgres 16 jetable : binaires dans `/usr/lib/postgresql/16/bin`, lancés par
   l'utilisateur `postgres` (`su postgres -s /bin/sh -c …`), dossier sous `/var/tmp`
   (le scratchpad ne lui est pas accessible) : `initdb -A trust -U arpent -D <dossier>`,
   `pg_ctl -D <dossier> -o '-p 55441 -c listen_addresses=127.0.0.1 -k <dossier>' start`,
   `createdb`. Exporter `ARPENT_TEST_POSTGRES_URL`. L'arrêter et le supprimer après.
2. `.venv/bin/python scripts/verify.py lint-py test-py integration` (partie Python).
   Les tests Postgres en série, jamais `-n` contre une seule base.
3. Dans le clone principal, branche extraite en `--detach`, après `npm ci` dans
   `frontend/` (fait le 29, à refaire si la machine a changé) :
   `.venv/bin/python scripts/verify.py test-front build e2e security lint-workflows`.
   `security` et `lint-workflows` demandent Docker (`dockerd` à relancer à la main, il
   ne tourne pas au démarrage) et un clone complet, pas un worktree. Dire nommément
   toute étape `NOT RUN`.
4. `.venv/bin/python scripts/mutate_diff.py --max-children 2` (ou par lots
   `--shard i/N` ; `--plan` donne N). Chaque survivant est tué par un test ou justifié
   dans le code (`# equivalent mutant: <raison>`).
5. PR : `gh api repos/WardenPro/arpent/pulls` (titre court ; description : quoi,
   pourquoi, ce qui a été vérifié), puis `subscribe_pr_activity`, puis fusion
   `gh api -X PUT repos/WardenPro/arpent/pulls/<n>/merge -f merge_method=squash`.
   Prévenir le propriétaire à chaque PR ouverte et à chaque fusion.

Pièges vus :

- **Faux échecs sous charge** : les tests de propriété (Hypothesis) ont une limite de
  200 ms par cas en local et aucune sur la CI ; `CI=true` charge le profil de la CI.
  Les tests du front ont une limite de 5 s par test : sous charge, 22 tests sur 1 597
  ont échoué par délai dépassé sur la branche recherche (ni un défaut, ni un succès :
  à refaire machine calme). `tests/test_url_safety.py` a échoué une fois de la même
  façon sur la branche curseurs, puis 44 passés relancé seul.
- Chaque copie de travail a son `.venv` : celui du clone principal teste le code du
  clone principal.
- CodeGraph est absent de ce clone : `Grep`/`Read` directement.
- Le serveur MCP `arpent` n'a pas de données ici (`artifacts/dvf.duckdb` manque).
- Les bancs du scratchpad (16 Go) sont perdus au recyclage : les chiffres utiles sont
  dans cette note.

## Comptes rendus des sous-agents à la coupure

### Étape 4 lancée, non terminée (rien à committer, HEAD inchangés)

- **recherche** : `lint-py` vert. `test-py` arrêté à 6 % sans échec. `integration` non
  lancée. Mutation coupée pendant « Running stats », aucun mutant testé ; plan :
  281 lignes, 5 lots. Survivants attendus par l'agent dans `arpent/wordindex.py`, non
  vus tourner : `decode("UTF-8")` dans `_text`, `timeout` et `isolation_level` des
  `sqlite3.connect`, `MAX_STALE + 2` dans `lookup`.
- **chat** : `lint-py` passé. `test-py` interrompu deux fois (7 %, 2 %) sans échec.
  `integration` verte auparavant sur ce même HEAD (16 passés, `alembic check` sans
  écart). Mutation : seul `--plan` a tourné, 65 lignes, 2 lots (`a_question_left`,
  `out_of_questions`, `Exhausted.__init__`, `require`, `enqueue`, `_fire`, `fire_due`,
  `begin` ; `held`, `post_message` et `create_run`, décorées, ne sont pas mutées).
- **journaux** : `lint-py` vert. `test-py` interrompu vers 5 % sans échec (30 tests
  par minute sous charge, soit environ 3 h). `integration` non lancée. Mutation :
  107 mutants sur `arpent/logs.py`, coupée pendant les statistiques, aucun testé.
- **avertissement** : `lint-py` vert. `test-py` tué vers 8 % sans échec. `integration`
  et mutation non lancées (9 mutants faits à la main la veille, tous tués).

### Communes (`82ef1db`, inachevé)

- **Le défaut du libellé existe**, reproduit par le vrai parseur leboncoin : la ville
  est stockée « Nantes 44000 ». « Nantes » rendait 0 annonce sur 6 dans l'explorateur,
  `rental_yield(city=…)`, `coverage.by_name` et `map_communes.place` ; `rent_market`
  n'en comptait que 3 sur 5.
- `insee_code` n'est rempli à l'écriture que si l'écrivain a le fichier DVF ; la part
  réelle en production n'est pas mesurée.
- **Fait** : `fac0ffc`, `duck.town_key` (Python) et `duck.town_sql` (DuckDB) partagent
  les mêmes motifs, test de propriété à 8 000 exemples. `82ef1db`, le filtre `city` de
  l'explorateur et `coverage.by_name` passent par `duck.town_match`, 7 tests rouges
  avant et verts après. Page filtrée par ville, CPU médian : 163 → 77 ms sur
  20 000 annonces, 1 593 → 399 ms sur 200 000 (machine chargée, ordres de grandeur).
- **Reste à faire** : `yields.commune_rentals` (et le repli des ventes quand la ville
  vient du libellé), `rent_market.py`, `tools/map_communes.place`, chacun avec son
  test. Suite ciblée de l'agent sur l'état committé en `82ef1db` : 450 tests passés
  (`test_commune_names`, `test_coverage`, `test_cache_search`, `test_api_listings`,
  `test_regression_listings`). Le filtre `city` des voitures reste évalué par annonce.

### Tri DVF (`134ff34`, tout committé, pas relu)

- **Lectures** : départage des égalités partout (`ORDER BY n DESC, dvf_h3.cell`, etc.).
- **Builders** : `dvf_h3` rangée par `(res, cell)`, index `dvf_h3_res_bbox` supprimé
  (jamais lu, 107 Mo pour une table de 123 Mo) ; `dvf` rangée par
  `code_commune, id_parcelle, date_mutation`, département par département.
- **Bases existantes** : fonctionnent sans rien faire ; `arpent-init` les range sur sa
  copie sans rien télécharger ; `--tidy` dans les deux builders.
- **Tests** : 228 passés sur les fichiers touchés, 60 sur `test_bootstrap.py`, ruff
  vert. `tests/test_row_order.py` : 16 lectures identiques sur base rangée et non
  rangée, alors que 11 diffèrent avec les requêtes de `main`.
- **Chiffres de l'agent** (France entière, 20 M de lignes, machine chargée) : cellules
  d'une vue 72 → 6 ms de CPU, 8 → 97 requêtes/s à 1 client, 10 → 110 à 32 clients.
  Ventes : autour d'un point 127 → 30 groupes lus, commune 19 → 3, parcelle 15 → 2.
  Base 1,41 → 0,94 Go. Ranger une base existante : 154 s, moins de 806 Mo de mémoire,
  2,3 Go de disque à côté. Le tri ajoute 97 s à 172 s d'ingestion.
- **Reste** : débit à 1, 4, 16, 32 clients sur la base des nouveaux builders ; mesure
  avec `claude/duckdb-curseurs` (fusion d'essai sans conflit, script prêt, pas
  lancé) ; builders sur DuckDB 1.1.3 ; coût d'un rafraîchissement ; la doc cite une
  seule vue de Lyon, pas une moyenne.

### Vente comparable (`5647c46`, inachevé, aucun test écrit)

- **Reproduit** : les trois cas divergent sur `main` ; sur 20 000 annonces
  synthétiques, SQL et Python diffèrent sur 110 ventes.
- **Écarts** : `\s`, `\w`, `\d`, `\b` sont ASCII en RE2 ; `(?i)` de RE2 ignore « İ » et
  « ı » ; le titre d'acheteur est touché aussi ; `kind` ou prix NULL donnent NULL en
  SQL là où Python n'avertit pas. Écart d'algorithme lu dans le code, non reproduit :
  la coupe des mentions niées n'est pas ce que fait `_mention`.
- **Fait** : `arpent/sale_sql.py` dérive le SQL des motifs de `scoring` ;
  `comparable_sql()` l'utilise ; `sale_warning` est intact. Les 27 cas de la
  reproduction concordent, ruff passe.
- **Justesse** : sur les 20 000 annonces, SQL et Python comptent tous deux 19 303
  ventes comparables (19 193 contre 19 303 avant). 328 tests existants passés.
- **Régression de coût à traiter avant de montrer** (20 000 annonces, avant → après) :
  toutes non lues 220 → 307 ms ; toutes lues par le store 61 → 82 ms ; coût fixe par
  requête 37 → 76 ms, payé même quand le store a tout lu. Cause pas encore cherchée.
- **Reste** : cette régression, le test de propriété `hypothesis`, le balayage
  Unicode, les tests qui tuent les mutants, la liste des autres paires Python/SQL
  (`keywords.py`, `commune_sql`).

## Mesures faites par la session principale

- **Carte, 4 M de ventes synthétiques** (req/s à 1 client / 16 clients) : DuckDB actuel
  66 / 26 ; sans le verrou seul 75 / 34 ; ClickHouse 80 / 80 ; DuckDB avec table triée
  par `(res, cell)` 190 / 156. Le tri est le gain principal ; ClickHouse n'apporte rien
  à cette taille.
- **Connexion** : 30 mauvais mots de passe au même instant, 30 vérifiés sur `main`,
  5 sur la branche Redis (25 refusés en 429). Sans Redis : 5 678 tests passés.
- **Curseurs** : pendant une lecture lente, une lecture rapide attendait 2,3 s sur
  `main`, 0,5 à 9 ms sur la branche. Carte + lectures de référence + lectures
  imbriquées pendant 6 remplacements du fichier : aucune erreur ni blocage sur la
  branche ; sur `main` le même essai lève `database with name "lbc" already exists`.
  78 fichiers de tests : 3 685 passés, 1 faux échec sous charge.
- **Recherche** : test différentiel indépendant, 6 graines × 600 recherches identiques.
- **Chat** : les 10 tests de course échouent sur `8c479c6` et passent sur la branche
  (SQLite et Postgres 16) ; 16 tests Postgres en série, 502 sur SQLite.
- **Journaux** : 9 secrets visibles sur `main`, 0 sur la branche ; 50 716 formes
  adverses de 64 000 caractères, la plus lente 35 ms ; 0 fuite sur 60 000 lignes
  coupées ; requête de 60 Ko 88 ms et `/healthz` 120 ms sous charge (2 397 et 8 685 ms
  avec le premier jet) ; 158 tests passés.
- **Avertissement** : 1 200 000 comparaisons avec `sale_warning` de `main`, 0 écart ;
  332 tests passés.
- **Communes** (jusqu'à `6705b31`) : `dvf_named` 3,7 ms contre 15,6 ms pour le
  `LOWER` de `main` sur 7 M de ventes (premier appel 292 ms) ; nom inconnu : zéro
  vente en 1,3 ms ; remplacement du fichier vu. 83 fichiers : 4 249 tests passés.

## Points à ne pas oublier

- **Conflits de fusion connus** (`git merge-tree`, à refaire sur les HEAD finals) :
  curseurs × communes sur `arpent/duck.py` ; communes × tri DVF sur
  `arpent/web/data.py` ; journaux × Redis sur `docs/THREAT_MODEL.md` (la seconde
  fusionnée renumérote sa menace en T30). Les autres paires parmi les six premières
  fusionnent proprement. ClickHouse, en réserve, entrerait en conflit avec Redis (neuf
  fichiers) et communes.
- **`SCHEMA_VERSION`** de `arpent/store.py` passe à 13 dans la branche recherche :
  toute branche suivante qui migre le schéma est à renuméroter.
- **Chat × Redis** : pas de conflit de lignes, mais un refus tardif de quota (levé par
  `begin` ou `enqueue`) sort du `try` où la branche Redis rend la tentative
  (`give_back`) : à raccorder dans la seconde fusionnée.
- **Vente comparable × avertissement** : les deux touchent à la lecture d'une vente
  (`scoring.sale_warning`, `web/data.py`) ; vérifier la fusion.
- **Non vérifié nulle part** : le relais du chat entre deux vrais processus API dans
  un navigateur ; les jobs CI Redis sur GitHub.

## Problèmes rencontrés et leur état

| Problème | État |
|---|---|
| Verrou DuckDB unique, recherche par balayage, API mono-processus | résolus (curseurs, recherche, Redis) |
| Deux réponses simultanées par conversation, file et quota contournables | résolus (chat) |
| Limites de connexion dépassables par envois simultanés | résolu (Redis) |
| Secrets dans les journaux, filtre quadratique | résolus (journaux) |
| Communes à « œ », `dvf_named` lent, cache par ville, cohorte, voitures | résolus (communes) ; les trois derniers relus, pas réessayés par la session |
| `lbc already exists` après un remplacement du fichier, connexion rouverte par appel | résolus (curseurs) |
| `sale_warning` recalculé par annonce | résolu (avertissement) |
| Tables `dvf` / `dvf_h3` non rangées | corrigé sur la branche tri DVF, **à relire** |
| Libellé de ville à code postal (« Nantes 44000 ») | à moitié corrigé (communes, `82ef1db`) : restent `yields`, `rent_market`, `map_communes` |
| `comparable_sql()` et `sale_warning` en désaccord | correctif en cours (`5647c46`), sans tests : **à finir** |
| `any_value(nom_commune)` : libellés non reproductibles, 343 codes INSEE à deux graphies (aussi dans `build_h3.py`) | signalé par l'agent du tri, **à confier** |
| `docker/dvf/Dockerfile` ne copie pas `build_h3.py` | signalé par l'agent du tri, **à confier** |
| Requête de la liste notée > 3 s pour ~1 500 annonces (banc de l'agent curseurs) | signalé, à mesurer après le tri DVF, **à confier** |
| `sale_warning` : environ 105 µs par annonce sans marque | couvert par la branche avertissement |
| Tests de propriété instables sous charge | expliqué (limite Hypothesis locale), rien à faire |

## Décisions qui reviennent encore au propriétaire

- Trace de débogage de l'assistant active par défaut (`ARPENT_ASSISTANT_TRACE`) : elle
  écrit questions, réponses et résultats d'outils dans les journaux. La couper par
  défaut ? (recommandé : oui)
- Communes homonymes (`rental_yield(city=…)`, `price_history`) : répondre « N communes
  s'appellent X » au lieu d'un chiffre mélangé ? Change la forme d'une réponse d'outil.
- `scoring.text_penalties` pèse trois fois plus que `sale_warning` dans la liste
  notée : le stocker à l'indexation demande une colonne et une version de schéma.
- Jetons d'invitation et de réinitialisation dans le chemin des liens (historique du
  navigateur) : les déplacer touche au front.
- Redis : refus en 503 quand Redis ne répond pas ; Redis ou Valkey ; à la sixième
  connexion simultanée d'une même adresse, réponse 429.
- Chat : doublons fermés en `error` ou en `stopped` ; comportement de l'ancienne API
  pendant un déploiement.
- Communes : tout garder dans une seule PR ; développer « St » en « Saint » pour tous
  les outils ; changement de clé de zone (une lecture payante anticipée par zone au
  déploiement).
- Tri DVF : ordre retenu par commune puis parcelle ; une variante « département puis
  courbe » fait 14 % de mieux sur les rectangles et 2,5 fois moins bien sur les
  communes.
- Vente comparable : relever le plancher `duckdb>=1.1` (la syntaxe des lambdas change
  entre 1.3 et 2.0) ; la première requête d'un processus paie une fois 0,2 à 0,5 s.
