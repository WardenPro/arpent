import type { ListingCard } from '../../api/client'
import { priceMove } from '../../lib/format'

/** What it cost when its owner put it in their favourites, against today; nothing
 * when it did not move. */
export function SinceKept({
  card,
  kept,
  // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
  className = 'truncate text-xs/5',
}: {
  card: ListingCard
  kept?: number | null
  className?: string
}) {
  const move = priceMove(kept, card.price)
  if (!move) return null
  return (
    <p className={`${className} font-medium ${move.down ? 'text-success-fg' : 'text-accent-fg'}`}>
      {move.amount} ({move.change}) depuis l’ajout
    </p>
  )
}
