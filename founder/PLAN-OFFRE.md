# Plan de l'offre : vendre l'expertise, pas les annonces

Ce qu'Arpent vend : **des agents IA spécialisés dans l'immobilier, des données déjà
croisées, et des calculs comme le cash-flow.** Les annonces et la carte servent à
entrer, elles ne sont pas le produit. Le prix visé est de 5 € par mois, avec un
quota, pour amortir l'IA et le scraping. Les avis qui ont mené ici sont dans
[AVIS-ET-IDEES.md](AVIS-ET-IDEES.md).

Fait : la preuve que la ville est suivie, et la séparation entre gratuit et abonné
(lots 1 et 2). L'abonnement s'ouvre à la main sur `/admin` ; le paiement, les alertes
dans l'heure et le cash-flow sur les fiches restent à faire.

## Gratuit et payant (proposition, à valider)

| | Gratuit | Abonné, 5 € par mois |
|---|---|---|
| Annonces, carte, fiches, écart au marché | oui | oui |
| Preuve que la ville est suivie | oui, avant de payer | oui |
| Favoris et alertes | une fois par jour | dans l'heure, avec l'écart au marché et le loyer estimé |
| Agents experts (budget, investisseur, foncier, compromis…) | 3 questions offertes, une seule fois | 30 questions par mois |
| Cash-flow | le résultat avant impôt, sur un bien | complet, tous les biens : impôts, vacance, travaux, régimes comparés, export |
| Prix d'offre conseillé | un bien | tous les biens |
| Documents lus par l'IA, tâches planifiées, veille IA | non | oui |

- **Ce qui est bloqué se voit** : un cadenas et une phrase qui dit ce que la fonction
  apporte. Jamais de faux chiffres floutés.
- **Le blocage est tenu par le serveur**, pas seulement caché à l'écran.
- **3 questions offertes coûtent environ 0,40 $ par inscrit.** Une question à l'Agent
  général coûte 0,13 $ avec Sonnet, 0,035 $ si une autre vient d'être posée, le double
  avec Opus (simulé par `scripts/mesure_cache.py`). Tous les mois, ce serait une dépense
  sans fin.
- **30 questions coûtent jusqu'à 4 $ par mois et par abonné**, sur les 5 € payés : à
  surveiller dans « Coût de l'assistant » avant d'ouvrir le paiement. Un spécialiste
  interrogé directement coûte 0,05 $, soit 1,50 $ pour 30 questions.
- **Le cash-flow ne coûte rien à calculer** : `POST /api/v1/cashflow` ne passe pas par
  l'IA. Il n'apparaît aujourd'hui que dans le chat ; il a sa place sur chaque fiche.

## Les alertes dans l'heure

**Choix : la notification Leboncoin sert de sonnette.** Une boîte e-mail dédiée reçoit
les alertes Leboncoin ; quand un message arrive pour une zone, le worker lit une page
des annonces les plus récentes de cette zone, et une seule.

| Pour une zone, par mois | Coût (0,0015 $ la page) |
|---|---:|
| Surveiller toutes les heures, jour et nuit | 1,08 $ |
| Sonnette, 5 nouvelles annonces par jour | 0,23 $ au plus |
| Sonnette, 10 nouvelles annonces par jour | 0,45 $ au plus |

- À partir de 24 nouveautés par jour dans une zone, surveiller coûte le même prix : la
  sonnette est donc plafonnée à une lecture par heure et par zone.
- Le message n'est qu'un signal : s'il change de forme, l'alerte marche encore. Il est
  aussi du texte venu de l'extérieur : expéditeur vérifié, aucun lien suivi, rien
  transmis à l'IA.
- Une zone est lue une fois pour tous ses abonnés.
- Le worker passe toutes les 15 minutes : l'heure tient **si** Leboncoin envoie vite.
- Le plafond actuel, 0,10 $ par jour pour tout le site, ne paierait que 2 zones
  surveillées toutes les heures. La sonnette aura son propre plafond.
- Les baisses de prix restent lues une fois par jour : cette sonnette n'annonce que les
  nouvelles annonces.

**À mesurer avant de développer** : le délai réel entre la mise en ligne et l'e-mail, et
le nombre d'alertes qu'un compte peut garder. Si l'e-mail n'arrive qu'une fois par jour,
la sonnette ne sert à rien et il reste la surveillance, sur les zones des abonnés.

## La preuve que la ville est suivie

Pour chaque commune, avec ce que la base contient déjà :

- les annonces en ligne, ventes et locations, et les sites d'où elles viennent ;
- la dernière lecture de la zone, et la part lue sur ce que Leboncoin annonçait
  (`area_sweeps`) ;
- le délai habituel entre la mise en ligne et le moment où Arpent l'a vue
  (`posted_at`, `first_seen_at`) ;
- le nombre de ventes DVF, donc si un prix d'offre est calculable ;
- un verdict : **bien suivie, en partie, pas encore**.

Elle dira aussi la vérité sur les villes mal suivies. Hors des zones que quelqu'un suit
ou a cherchées, le dépôt ne prévoit de relecture régulière que pour la Haute-Savoie et
l'Ain. Pour les autres, afficher « pas encore suivie » et un bouton « Suivre ma ville »
vaut mieux qu'une promesse.

## L'ordre des lots

Un lot = une PR, montrée en maquettes avant.

1. **Preuve de la ville** : panneau de la carte et recherche par ville. Aucun coût,
   aucune décision en attente.
2. **Gratuit ou abonné** : le statut sur le compte, les cadenas, la page Tarifs. L'admin
   ouvre l'abonnement à la main : on teste avec de vrais utilisateurs sans encaisser.
3. **Cash-flow sur chaque fiche**, avec l'export vers un tableur.
4. **Alertes dans l'heure**, après la mesure ci-dessus.
5. **Paiement**, un mois sans renouvellement, une fois la partie légale réglée.

## Ce qui revient au propriétaire

- **La liste gratuit / payant** ci-dessus.
- **Les comptes déjà invités** : je propose de les passer abonnés sans rien payer.
- **La boîte e-mail et le compte Leboncoin** des alertes : à créer par vous.
- **Le droit** : reprendre des annonces Leboncoin dans un service payant est le risque
  principal. De mémoire (à revérifier), Leboncoin a déjà gagné en justice contre un site
  qui reprenait ses annonces immobilières. À voir avec un avocat avant le lot 5, avec les
  mentions légales et le statut. Vendre l'expertise plutôt que les annonces réduit ce
  risque sans le supprimer.
