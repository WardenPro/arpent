# Logo Arpent — guide d'usage

**L'idée** : une parcelle vue du dessus, dont l'arc de l'arpenteur, tracé depuis
un coin, mesure la surface — c'est le geste d'« arpenter ».

## Fichiers

| Besoin | Fichier |
| --- | --- |
| Symbole seul | `svg/arpent-symbol-color.svg` (`-black`, `-white`) |
| Symbole sous 48 px | `svg/arpent-symbol-small.svg` |
| Logo horizontal | `svg/arpent-horizontal-color.svg` (`-color-dark`, `-black`, `-white`) |
| Logo empilé | `svg/arpent-stacked-color.svg` (mêmes variantes) |
| Nom seul | `svg/arpent-wordmark-*.svg` |
| Web / PWA | `web/` (favicon, icônes d'app, manifeste, extrait `<head>`) |
| Planche de présentation | `board/` |

Les SVG sont générés par `source/build.py` (`python3 build.py <dossier>`). Le nom
est dessiné à la main : ne pas le recomposer avec une police.

## Couleurs

| Rôle | Valeur | Note |
| --- | --- | --- |
| Orange Arpent | `#F0612D` | ≈ 3,2:1 sur blanc : correct pour un graphisme, pas pour du petit texte |
| Encre | `#1F1F1F` | texte du logo, fonds sombres |
| Blanc | `#FFFFFF` | fonds clairs, logo inversé |

## Zone de protection et tailles minimales

- Autour du symbole : un espace libre égal à la largeur du sillon (28 unités sur
  la grille de 256).
- Autour des logos horizontal et empilé : ¼ de la hauteur du symbole.
- Symbole : 16 px minimum ; en dessous de 48 px, utiliser la coupe réduite.
- Logo horizontal : 96 px de large minimum.

## Fonds autorisés

- Blanc ou clair : versions `-color` ou `-black`.
- `#1F1F1F` ou sombre : versions `-color-dark` ou `-white`.
- Photo chargée : seulement sur un aplat, jamais directement sur l'image.

## À ne pas faire

- Recolorer la tuile ou le sillon.
- Étirer, déformer ou faire pivoter le symbole.
- Ajouter ombre, dégradé, contour ou tout autre effet.
- Recomposer le nom avec une police.
- Réduire la zone de protection.

## Avant un usage public

Aucune recherche d'antériorité de marque n'a été faite sur le nom ni sur le
symbole. À faire (INPI / EUIPO) avant tout usage commercial ou dépôt.
