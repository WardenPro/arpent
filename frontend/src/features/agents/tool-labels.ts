/** What an agent consults, said in a few words: the agents page lists these
 *  instead of raw tool names. A tool missing here shows under its own name. */
export const LABELS: Record<string, string> = {
  borrowing_capacity: 'Capacité d’emprunt',
  cache_stats: 'État du cache',
  detect_underpriced: 'Biens sous le marché',
  detect_underpriced_cars: 'Voitures sous leur cote',
  dossier: 'Dossier d’un lieu',
  dpe: 'Diagnostics DPE',
  dvf: 'Ventes DVF',
  dvf_db_info: 'Base DVF',
  dvf_stats: 'Prix DVF',
  electricity_tariff: 'Tarif d’électricité',
  geocode: 'Géocodage',
  georisques: 'Géorisques',
  guide: 'Marche à suivre',
  insee_lookup: 'Codes INSEE',
  list_georisques_kinds: 'Types de risques',
  list_poi_categories: 'Types de lieux',
  list_sites: 'Sites d’annonces',
  listing_facts: 'Chiffres d’une annonce',
  listings_gap: 'Écart au marché',
  listings_stats: 'Statistiques d’annonces',
  offer_advice: 'Prix d’offre conseillé',
  opendata_market: 'Prix par commune',
  parcel: 'Cadastre et zonage',
  pois: 'Écoles et commerces',
  present_cashflow: 'Carte de cash-flow',
  present_chart: 'Graphique',
  present_listings: 'Carte d’annonces',
  present_price_chart: 'Courbe des prix DVF',
  property_tax_estimate: 'Taxe foncière',
  rent_capacity: 'Loyer supportable',
  rent_estimate: 'Loyer estimé',
  rental_cashflow: 'Cash-flow locatif',
  rental_yield: 'Rendement locatif',
  search_cache: 'Annonces en cache',
}

/** The listing helpers (`list_*`) say nothing to a reader: the page leaves them out. */
export function shownTools(names: readonly string[]): string[] {
  return names.filter((n) => !n.startsWith('list_'))
}

export function toolLabel(name: string): string {
  return LABELS[name] ?? name
}
