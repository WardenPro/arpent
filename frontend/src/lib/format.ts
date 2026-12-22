import type { ListingCard, MapPoi } from '../api/client'
import { furnishedLabel } from './furnished'

const euros = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })

/** « 234 700 € », or « 1 400 € /mois » for a rental (capture 3). */
export function formatPrice(price: number | null | undefined, kind?: string | null): string {
  if (price == null) return 'Prix non communiqué'
  const base = `${euros.format(price)} €`
  return kind === 'for_rent' ? `${base} /mois` : base
}

const rentRate = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 })

export function formatPpsqm(value: number | null | undefined, kind?: string | null): string | null {
  if (value == null) return null
  return kind === 'for_rent' ? `${rentRate.format(value)} €/m²/mois` : `${euros.format(value)} €/m²`
}

const pct = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })
const sign = (moved: number) => ['−', '', '+'][Math.sign(moved) + 1]!

/** « −3,9 % », « +2 % », « 0 % »: a price against an earlier one. */
export function formatChange(from: number, to: number): string {
  const moved = (to / from - 1) * 100
  return `${sign(moved)}${pct.format(Math.abs(moved))} %`
}

/** « 1 € » stands for no price at all (arpent/scoring.py). */
const SYMBOLIC = 1

/** How a price moved, « −15 000 € » and « −5,2 % »; null when it did not, or
 * when one of the two is unknown or symbolic. */
export function priceMove(
  from: number | null | undefined,
  to: number | null | undefined,
): { amount: string; change: string; down: boolean } | null {
  if (!from || !to || Math.min(from, to) <= SYMBOLIC || Math.round(from) === Math.round(to))
    return null
  const moved = to - from
  return {
    amount: `${sign(moved)}${euros.format(Math.abs(moved))} €`,
    change: formatChange(from, to),
    // Stryker disable next-line EqualityOperator: two prices that round apart never move by 0
    down: moved < 0,
  }
}

export const PROPERTY_LABELS: Record<string, string> = {
  apartment: 'Appartement',
  house: 'Maison',
  immeuble: 'Immeuble',
  land: 'Terrain',
  parking: 'Parking',
  other: 'Autre',
}

/** « Appartement, 4 pièces, 76 m² » — or « Peugeot 208, 2019, 45 000 km » for a car. */
export function describe(card: ListingCard): string {
  if (card.kind === 'car') {
    const name = [card.brand, card.model].filter(Boolean).join(' ')
    const km = card.mileage_km != null ? `${euros.format(card.mileage_km)} km` : null
    return [name || 'Véhicule', card.year, km].filter(Boolean).join(', ')
  }
  const parts = [PROPERTY_LABELS[card.property_type ?? ''] ?? 'Bien']
  if (card.rooms) parts.push(`${card.rooms} pièce${card.rooms > 1 ? 's' : ''}`)
  if (card.surface) parts.push(`${euros.format(card.surface)} m²`)
  return parts.join(', ')
}

/** « La Ciotat (13600) ». */
export function place(card: Pick<ListingCard, 'city' | 'zipcode'>): string {
  // On truthiness both ways: an empty city must not hide the zipcode.
  const city = card.city?.trim()
  const zipcode = card.zipcode?.trim()
  if (city && zipcode) return `${city} (${zipcode})`
  return city || zipcode || ''
}

/** « Maison à vendre », « Appartement à louer » (the map view's column). */
export function headline(card: Pick<ListingCard, 'kind' | 'property_type'>): string {
  const type = PROPERTY_LABELS[card.property_type ?? ''] ?? 'Bien'
  if (card.kind === 'for_rent') return `${type} à louer`
  if (card.kind === 'for_sale') return `${type} à vendre`
  return type
}

/**
 * A map pin, read aloud: « Appartement à vendre, Nancy — 2 p. · 50 m² — 100 000 € »,
 * and for a rental whether it is furnished, when the ad says so.
 */
export function pinLabel(
  l: Pick<
    ListingCard,
    'kind' | 'property_type' | 'city' | 'rooms' | 'surface' | 'price' | 'furnished'
  >,
): string {
  const where = shortFacts({ ...l, zipcode: null })
  const state = l.kind === 'for_rent' ? furnishedLabel(l.furnished)?.toLowerCase() : null
  const what = [headline(l), state, where].filter(Boolean).join(', ')
  return [what, formatPrice(l.price, l.kind)].join(' — ')
}

/** « Bordeaux (33200) — 5 p. · 91 m² ». */
export function shortFacts(
  card: Pick<ListingCard, 'city' | 'zipcode' | 'rooms' | 'surface'>,
): string {
  const size = [
    card.rooms ? `${card.rooms} p.` : null,
    card.surface ? `${euros.format(card.surface)} m²` : null,
  ]
    .filter(Boolean)
    .join(' · ')
  return [place(card), size].filter(Boolean).join(' — ')
}

export function sellerLabel(kind: string | null | undefined): string | null {
  if (kind === 'private') return 'Particulier'
  if (kind === 'pro') return 'Professionnel'
  return null
}

/**
 * « Opportunité, 28 % sous le marché » when the price sits clearly below its
 * local market. Small gaps are noise in a median of a few dozen sales, so
 * under 5 % the card says nothing rather than over-promise.
 */
export function opportunity(decote: number | null | undefined): string | null {
  if (decote == null || decote < 5) return null
  return `Opportunité, ${Math.round(decote)} % sous le marché`
}

/** « 12 % sous le marché », « 4 % au-dessus du marché »: the gap itself, however small; null when there is none to give. */
export function marketGap(decote: number | null | undefined): string | null {
  if (decote == null) return null
  const pct = Math.round(Math.abs(decote))
  if (pct === 0) return 'Au prix du marché'
  // Stryker disable next-line EqualityOperator: a gap of 0 has already returned
  return `${pct} % ${decote > 0 ? 'sous le' : 'au-dessus du'} marché`
}

// The estimate's confidence (arpent/scoring.py `confidence_label`) in French.
const CONFIDENCE = new Map([
  ['high', 'haute'],
  ['medium', 'moyenne'],
  ['low', 'faible'],
])

/** « haute », « moyenne », « faible »; a label the scoring does not know reads as it came. */
export function confidenceLabel(confidence: string): string {
  return CONFIDENCE.get(confidence) ?? confidence
}

export function formatDate(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return ''
  return new Date(epochSeconds * 1000).toLocaleDateString('fr-FR', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })
}

/** « 22 déc. »: a day close enough to need no year. */
export function formatDay(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toLocaleDateString('fr-FR', {
    day: 'numeric',
    month: 'short',
  })
}

const km = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })

/** « 820 m », « 1,2 km ». */
export function formatDistance(metres: number): string {
  return metres < 1000 ? `${euros.format(metres)} m` : `${km.format(metres / 1000)} km`
}

const LEVEL_NAMES: Record<string, string> = {
  maternelle: 'maternelle',
  elementaire: 'élémentaire',
  college: 'collège',
  lycee: 'lycée',
}

/** « Gare : Nancy-Ville », « École Jules Ferry (maternelle, élémentaire), privé ». */
export function poiLabel(p: Pick<MapPoi, 'kind' | 'name' | 'levels' | 'public'>): string {
  if (p.kind === 'station') return `Gare : ${p.name}`
  const levels = (p.levels ?? []).map((l) => LEVEL_NAMES[l] ?? l).join(', ')
  return `${p.name}${levels ? ` (${levels})` : ''}${p.public === false ? ', privé' : ''}`
}

export type SchoolLevel = 'maternelle' | 'elementaire' | 'college' | 'lycee'

/** A school level as the filters and chips say it (none: a maternelle or an élémentaire). */
export const SCHOOL_LEVEL_LABELS: Record<SchoolLevel, string> = {
  maternelle: 'École maternelle',
  elementaire: 'École élémentaire',
  college: 'Collège',
  lycee: 'Lycée',
}
const SCHOOL_SHORT: Record<SchoolLevel, string> = {
  maternelle: 'Maternelle',
  elementaire: 'Élémentaire',
  college: 'Collège',
  lycee: 'Lycée',
}

/** What the distances are worth, said wherever they are shown. */
export const PROXIMITY_CAVEAT =
  'Distances approximatives, à vol d’oiseau : position de l’annonce floutée de quelques centaines de mètres.'

/** To the nearest 10 m: the ad's point is blurred by far more than that. */
const roughly = (metres: number) =>
  formatDistance(metres < 1000 ? Math.round(metres / 10) * 10 : metres)

/**
 * « Gare 450 m · École 200 m »: the nearest train station and school of an
 * ad, the school of the level searched for when there is one.
 */
export function proximityLine(
  proximity: ListingCard['proximity'],
  level?: SchoolLevel | null,
): string | null {
  if (!proximity) return null
  const parts: string[] = []
  if (proximity.station_m != null) parts.push(`Gare ${roughly(proximity.station_m)}`)
  const school = level ? proximity[`${level}_m`] : proximity.ecole_m
  if (school != null) parts.push(`${level ? SCHOOL_SHORT[level] : 'École'} ${roughly(school)}`)
  return parts.length ? parts.join(' · ') : null
}

export function formatCount(n: number, one: string, many: string): string {
  return `${euros.format(n)} ${n > 1 ? many : one}`
}

/** When a message was sent: « 23:14 » today, « 9 déc., 23:14 » another day of
 * the year, « 9 déc. 2025, 23:14 » further back. `now` in epoch seconds. */
export function formatMessageTime(epochSeconds: number, now = Date.now() / 1000): string {
  const at = new Date(epochSeconds * 1000)
  const today = new Date(now * 1000)
  const time = at.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })
  if (at.toDateString() === today.toDateString()) return time
  const day = at.toLocaleDateString('fr-FR', {
    day: 'numeric',
    month: 'short',
    ...(at.getFullYear() === today.getFullYear() ? {} : { year: 'numeric' }),
  })
  return `${day}, ${time}`
}

/** The full date, for a tooltip: « mercredi 9 décembre 2026 à 23:14:05 ». */
export function formatFullDate(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toLocaleString('fr-FR', {
    dateStyle: 'full',
    timeStyle: 'medium',
  })
}

/** « 34 jours », « 1 jour », « moins d’un jour »; nothing when unknown. */
export function onlineFor(days: number | null | undefined): string | null {
  if (days == null) return null
  const d = Math.round(days)
  if (d < 1) return 'moins d’un jour'
  return `${new Intl.NumberFormat('fr-FR').format(d)} jour${d > 1 ? 's' : ''}`
}
