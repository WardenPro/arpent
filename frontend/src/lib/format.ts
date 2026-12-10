import type { ListingCard } from '../api/client'

const euros = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })

/** « 234 700 € », or « 1 400 € /mois » for a rental (capture 3). */
export function formatPrice(price: number | null | undefined, kind?: string | null): string {
  if (price == null) return 'Prix non communiqué'
  const base = `${euros.format(price)} €`
  return kind === 'for_rent' ? `${base} /mois` : base
}

export function formatPpsqm(value: number | null | undefined): string | null {
  return value == null ? null : `${euros.format(value)} €/m²`
}

export const PROPERTY_LABELS: Record<string, string> = {
  apartment: 'Appartement',
  house: 'Maison',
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

/** A map pin, read aloud: « Appartement à vendre, Nancy — 2 p. · 50 m² — 100 000 € ». */
export function pinLabel(
  l: Pick<ListingCard, 'kind' | 'property_type' | 'city' | 'rooms' | 'surface' | 'price'>,
): string {
  const where = shortFacts({ ...l, zipcode: null })
  return [headline(l) + (where ? `, ${where}` : ''), formatPrice(l.price, l.kind)].join(' — ')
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

export function formatDate(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return ''
  return new Date(epochSeconds * 1000).toLocaleDateString('fr-FR', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })
}

const km = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })

/** « 820 m », « 1,2 km ». */
export function formatDistance(metres: number): string {
  return metres < 1000 ? `${euros.format(metres)} m` : `${km.format(metres / 1000)} km`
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
