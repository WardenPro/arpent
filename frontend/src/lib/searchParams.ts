import type { Chip, SearchFilters } from '../api/client'
import { fromChoice, furnishedLabel } from './furnished'
import { formatDistance, PROPERTY_LABELS, SCHOOL_LEVEL_LABELS, type SchoolLevel } from './format'

/**
 * The explorer's state lives in the URL (`/annonces?city=La+Ciotat&q=vue+mer`):
 * a search can be bookmarked, shared, and survives a reload; the back button
 * undoes a filter. Parameter names are the API's own, so the URL is also the
 * query the page sends.
 */

type Kind = NonNullable<SearchFilters['kind']>
export type Sort = NonNullable<SearchFilters['sort']>

const NUMBERS = [
  'price_min',
  'price_max',
  'surface_min',
  'surface_max',
  'rooms_min',
  'year_min',
  'year_max',
  'mileage_max',
  'radius_km',
  'seen_days',
  'station_max_m',
  'school_max_m',
] as const
const STRINGS = [
  'q',
  'city',
  'zipcode',
  'department',
  'brand',
  'model',
  'fuel',
  'gearbox',
  'near',
] as const
const ENUMS = {
  kind: ['for_sale', 'for_rent', 'car'],
  property_type: ['apartment', 'house', 'immeuble', 'land', 'parking', 'other'],
  dpe_max: ['A', 'B', 'C', 'D', 'E', 'F', 'G'],
  seller_kind: ['private', 'pro'],
  school_level: ['maternelle', 'elementaire', 'college', 'lycee'],
  sort: [
    'recent',
    'relevance',
    'discount',
    'price_asc',
    'price_desc',
    'ppsqm_asc',
    'ppsqm_desc',
    'surface_desc',
    'station_asc',
    'school_asc',
  ],
} as const

export const SORT_LABELS: Record<Sort, string> = {
  recent: 'Plus récentes',
  relevance: 'Pertinence',
  discount: 'Décote',
  price_asc: 'Prix croissant',
  price_desc: 'Prix décroissant',
  ppsqm_asc: '€/m² croissant',
  ppsqm_desc: '€/m² décroissant',
  surface_desc: 'Surface',
  station_asc: 'Gare proche',
  school_asc: 'École proche',
}

export const DEFAULT_KIND: Kind = 'for_sale'
export const DEFAULT_SORT: Sort = 'recent'

type Mutable = Record<string, string | number | boolean | null | undefined>

/** Furnished or not is a rental's question: any other kind drops the filter. */
const isRental = (kind: unknown) => kind === 'for_rent'

export function filtersFromParams(params: URLSearchParams): SearchFilters {
  const out: Mutable = {}
  for (const key of NUMBERS) {
    const raw = params.get(key)
    const n = raw == null || raw === '' ? NaN : Number(raw)
    if (Number.isFinite(n) && n >= 0) out[key] = n
  }
  for (const key of STRINGS) {
    const raw = params.get(key)?.trim()
    if (raw) out[key] = raw
  }
  for (const [key, allowed] of Object.entries(ENUMS)) {
    const raw = params.get(key)
    // A stale or hand-edited URL must not reach the API as a 422.
    if (raw && (allowed as readonly string[]).includes(raw)) out[key] = raw
  }
  const furnished = fromChoice(params.get('furnished'))
  if (furnished !== undefined && isRental(out.kind)) out.furnished = furnished
  return out as SearchFilters
}

export function paramsFromFilters(filters: SearchFilters): URLSearchParams {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(filters)) {
    if (value == null || value === '') continue
    if (key === 'kind' && value === DEFAULT_KIND) continue
    if (key === 'sort' && value === DEFAULT_SORT) continue
    if (key === 'furnished' && !isRental(filters.kind)) continue
    params.set(key, String(value))
  }
  // Same search, same URL, whatever order the filters were set in.
  params.sort()
  return params
}

export function keywordTerms(q: string | null | undefined): string[] {
  return (q ?? '')
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean)
}

const euros = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })
const SELLERS: Record<string, string> = { private: 'Particulier', pro: 'Professionnel' }

const LABELS: [Exclude<keyof SearchFilters, 'furnished'>, (v: string | number) => string][] = [
  ['property_type', (v) => PROPERTY_LABELS[v] ?? String(v)],
  ['city', String],
  ['zipcode', String],
  ['department', (v) => `Dépt. ${v}`],
  ['price_min', (v) => `≥ ${euros.format(Number(v))} €`],
  ['price_max', (v) => `≤ ${euros.format(Number(v))} €`],
  ['surface_min', (v) => `≥ ${v} m²`],
  ['surface_max', (v) => `≤ ${v} m²`],
  ['rooms_min', (v) => `${v} pièces et +`],
  ['dpe_max', (v) => `DPE ${v} ou mieux`],
  ['seller_kind', (v) => SELLERS[v] ?? String(v)],
  ['seen_days', (v) => `Vues depuis ${v} j`],
  ['brand', String],
  ['model', String],
  ['year_min', (v) => `Depuis ${v}`],
  ['mileage_max', (v) => `≤ ${euros.format(Number(v))} km`],
  ['near', () => 'Autour d’un point'],
  ['station_max_m', (v) => `Gare ≤ ${formatDistance(Number(v))}`],
]

/** « Collège ≤ 800 m »; the level alone (a sort by the nearest collège) is a chip too. */
function schoolChip(filters: SearchFilters): Chip | null {
  const level = filters.school_level as SchoolLevel | null | undefined
  const what = level ? SCHOOL_LEVEL_LABELS[level] : 'École'
  if (filters.school_max_m != null)
    return { field: 'school_max_m', label: `${what} ≤ ${formatDistance(filters.school_max_m)}` }
  if (level) return { field: 'school_level', label: `Niveau : ${what.toLowerCase()}` }
  return null
}

/**
 * The removable pills (« Appartement × · La Ciotat × · Vue mer × »), derived
 * from the filters so they can never disagree with what was searched. One
 * pill per keyword term, so « vue mer » can go while « piscine » stays.
 */
export function chipsFromFilters(filters: SearchFilters): Chip[] {
  const chips: Chip[] = []
  for (const [field, label] of LABELS) {
    const value = filters[field]
    if (value != null && value !== '') chips.push({ field, label: label(value) })
  }
  const furnished = furnishedLabel(filters.furnished)
  if (furnished) chips.push({ field: 'furnished', label: furnished })
  const school = schoolChip(filters)
  if (school) chips.push(school)
  for (const term of keywordTerms(filters.q)) {
    chips.push({ field: 'q', value: term, label: term.charAt(0).toUpperCase() + term.slice(1) })
  }
  return chips
}

export function removeChip(filters: SearchFilters, chip: Chip): SearchFilters {
  const next: Mutable = { ...filters }
  if (chip.field === 'q') {
    const rest = keywordTerms(filters.q).filter((t) => t !== chip.value)
    next.q = rest.length ? rest.join(', ') : undefined
  } else {
    delete next[chip.field]
    if (chip.field === 'near') delete next.radius_km
    // The level belongs to the distance: « Collège ≤ 800 m » goes as one.
    if (chip.field === 'school_max_m') delete next.school_level
  }
  return next as SearchFilters
}

/** « Tout effacer »: the mode and the sort are how you look, not what you look for. */
export function clearFilters(filters: SearchFilters): SearchFilters {
  return { kind: filters.kind, sort: filters.sort }
}

/** Fields the « Filtres » drawer edits — the count on its button. */
export const DRAWER_FIELDS = [
  'furnished',
  'property_type',
  'price_min',
  'price_max',
  'surface_min',
  'surface_max',
  'rooms_min',
  'dpe_max',
  'seller_kind',
  'seen_days',
  'station_max_m',
  'school_max_m',
  'school_level',
] as const

export function drawerCount(filters: SearchFilters): number {
  return DRAWER_FIELDS.filter((f) => filters[f] != null).length
}

/**
 * A new search-box query replaces what is searched but keeps the sort, and
 * the mode unless the text names one (« location T3 … »).
 */
export function applyParsed(
  current: SearchFilters,
  parsed: Record<string, unknown>,
): SearchFilters {
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(parsed)) if (v != null) params.set(k, String(v))
  // Set before the filters are read: « meublé » alone still filters a page of rentals.
  const kind = filtersFromParams(params).kind ?? current.kind
  // « undefined » is no kind, and is dropped when read back.
  params.set('kind', String(kind))
  return { ...filtersFromParams(params), sort: current.sort }
}
