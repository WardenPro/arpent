import { useFavorites } from '../../api/account'
import type { ListingCard, SavedListing } from '../../api/client'
import { MAX_CARDS, useFavoriteCards } from '../../api/listings'
import { useNarrowScreen } from '../../lib/useNarrowScreen'
import { Ads, AdsSkeleton } from './Ads'
import { Pager } from './Pager'
import { Notice, Section } from './Section'
import { usePages } from './usePages'

const TITLE = 'Favoris'
const SHOWN = 2

/** What was kept when the heart was pressed, for an ad the server no longer has. */
function fromSnapshot(saved: SavedListing): ListingCard {
  return {
    ...saved,
    // Stryker disable next-line StringLiteral: the home page never shows the site
    site: '',
    images: saved.image ? [saved.image] : [],
    excerpt: '',
    is_new: false,
  }
}

/** « Favoris » : photo and description, two at a time, or swiped on a phone. */
export function Favorites() {
  const query = useFavorites()
  const favorites = query.data ?? []
  const phone = useNarrowScreen()
  const pages = usePages(favorites, phone ? favorites.length : SHOWN)
  // All at once, so turning a page waits for nothing. Past what one call
  // answers, the rest is drawn from its snapshot.
  const found = useFavoriteCards(favorites.slice(0, MAX_CARDS).map((f) => f.id))
  const cards = new Map(found.data?.map((c) => [c.id, c]))
  return (
    <Section id="home-favorites" title={TITLE} steer={<Pager what={TITLE} {...pages} />}>
      {query.isPending || (favorites.length > 0 && found.isPending) ? (
        <AdsSkeleton label="Chargement des favoris…" room={SHOWN} />
      ) : query.isError ? (
        <Notice>Favoris indisponibles.</Notice>
      ) : favorites.length === 0 ? (
        <Notice>Aucun favori. Touchez le cœur d’une annonce pour la retrouver ici.</Notice>
      ) : (
        <Ads
          cards={pages.shown.map((f) => cards.get(f.id) ?? fromSnapshot(f))}
          room={SHOWN}
          described
        />
      )}
    </Section>
  )
}
