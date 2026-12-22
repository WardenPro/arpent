import { cardOf, useFavorites } from '../../api/account'
import type { Favorite, ListingCard } from '../../api/client'
import { useFavoriteCards } from '../../api/listings'
import { comparable, MAX_COMPARED } from '../../lib/comparison'

/** An ad to compare: as it was kept when it is one of the reader's favourites, else as the site has it. */
export interface Compared {
  card: ListingCard
  favorite?: Favorite
}

/**
 * The ads named by a comparison, in its order: those of the kind of the first
 * one, four at most. An ad the site no longer has is only shown to who kept it.
 */
export function useCompared(asked: string[]) {
  const favorites = useFavorites()
  const kept = (id: string) => favorites.data?.find((f) => f.id === id)
  const others = favorites.data ? asked.filter((id) => !kept(id)) : []
  const cards = useFavoriteCards(others)
  const reads = others.length > 0 ? [favorites, cards] : [favorites]
  const found = asked.flatMap((id): Compared[] => {
    const favorite = kept(id)
    const card = favorite ? cardOf(favorite) : cards.data?.find((c) => c.id === id)
    return card ? [{ card, favorite }] : []
  })
  const kind = found.map((a) => a.card.kind).find(comparable)
  const ads = found.filter((a) => a.card.kind === kind).slice(0, MAX_COMPARED)
  return {
    ads,
    /** How many of the ads asked for are not shown. */
    left: asked.length - ads.length,
    isPending: reads.some((q) => q.isPending),
    // A refresh that fails leaves what is already shown.
    isError: reads.some((q) => q.isError && !q.data),
    retry: () => reads.forEach((q) => void q.refetch()),
  }
}
