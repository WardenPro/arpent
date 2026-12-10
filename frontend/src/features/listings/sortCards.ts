import type { ListingCard } from '../../api/client'
import type { Sort } from '../../lib/searchParams'

const BY: Partial<Record<Sort, (c: ListingCard) => number | null | undefined>> = {
  price_asc: (c) => c.price,
  price_desc: (c) => (c.price == null ? null : -c.price),
  ppsqm_asc: (c) => c.price_per_sqm,
  ppsqm_desc: (c) => (c.price_per_sqm == null ? null : -c.price_per_sqm),
  surface_desc: (c) => (c.surface == null ? null : -c.surface),
  discount: (c) => (c.market?.decote_pct == null ? null : -c.market.decote_pct),
  recent: (c) => (c.first_seen_at == null ? null : -c.first_seen_at),
}

/** The picks in the order asked for; « Pertinence » is the assistant's own. An
 * ad without the figure goes last, the others keep their order among equals. */
export function sortCards(cards: ListingCard[], sort: Sort): ListingCard[] {
  const key = BY[sort]
  if (!key) return cards
  return [...cards].sort((a, b) => {
    const x = key(a)
    const y = key(b)
    if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1
    return x - y
  })
}
