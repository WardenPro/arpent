import type { ListingDetail } from '../../api/client'
import { formatCount } from '../../lib/format'

export type Level = ListingDetail['price_history'][number]

const pct = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })

/** The prices the ad went through: a level at the price of the one before it is the same price, seen again. */
export function priceLevels(seen: Level[]): Level[] {
  return seen.filter((l, i) => l.price !== seen[i - 1]?.price)
}

/** A drop from a level to the next: two in a row never have the same price (see `priceLevels`). */
export const fell = (from: Level, to: Level): boolean => Math.sign(from.price - to.price) === 1

/** « −3,9 % », « +2 % », « 0 % »: a price against an earlier one. */
export function change(from: number, to: number): string {
  const moved = (to / from - 1) * 100
  return `${['−', '', '+'][Math.sign(moved) + 1]!}${pct.format(Math.abs(moved))} %`
}

/** « 2 baisses », « 1 baisse et 1 hausse »: how the price moved, level to level. */
export function moves(levels: Level[]): string {
  const drops = levels.filter((l, i) => i > 0 && fell(levels[i - 1]!, l)).length
  const raises = levels.length - 1 - drops
  return [
    drops > 0 && formatCount(drops, 'baisse', 'baisses'),
    raises > 0 && formatCount(raises, 'hausse', 'hausses'),
  ]
    .filter(Boolean)
    .join(' et ')
}
