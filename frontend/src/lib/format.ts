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
  if (card.city && card.zipcode) return `${card.city} (${card.zipcode})`
  return card.city ?? card.zipcode ?? ''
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

export function formatCount(n: number, one: string, many: string): string {
  return `${euros.format(n)} ${n > 1 ? many : one}`
}
