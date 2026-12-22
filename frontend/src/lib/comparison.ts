import type { ListingCard } from '../api/client'

export const MIN_COMPARED = 2
export const MAX_COMPARED = 4

/** The ads named by a URL parameter, « a1,b2 »: each once, in the order chosen. */
export function readIds(value: string | null): string[] {
  return [...new Set((value ?? '').split(',').filter(Boolean))]
}

/** The comparison of these ads: its address holds all of it, so it can be kept or reopened. */
export function compareUrl(ids: string[]): string {
  return `/favoris/comparer?biens=${ids.map(encodeURIComponent).join(',')}`
}

/** A sale compares with a sale, a rental with a rental; anything else with nothing. */
export function comparable(kind: ListingCard['kind']): boolean {
  return kind === 'for_sale' || kind === 'for_rent'
}

/**
 * Which values of a row are its best: the lowest, or the highest. None when
 * fewer than two are known, or when they are all the same.
 */
export function bestOf(values: (number | null)[], better: 'low' | 'high'): boolean[] {
  const known = values.filter((v) => v !== null)
  const best = better === 'low' ? Math.min(...known) : Math.max(...known)
  // A value alone is its own best: nothing differs from it.
  const tells = known.some((v) => v !== best)
  return values.map((v) => tells && v === best)
}
