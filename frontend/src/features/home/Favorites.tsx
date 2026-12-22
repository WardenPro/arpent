import { useFavorites } from '../../api/account'
import type { ListingCard, SavedListing } from '../../api/client'
import { MAX_CARDS, useFavoriteCards } from '../../api/listings'
import { SkeletonGroup } from '../../components/Skeleton'
import { useUnroll } from '../../components/useUnroll'
import { ListingCardSkeleton, ListingCardView } from '../listings/ListingCardView'
import { Notice, Section } from './Section'

const SHOWN = 6

/** What was kept when the heart was pressed, for an ad the server no longer has. */
function fromSnapshot(saved: SavedListing): ListingCard {
  return {
    ...saved,
    site: '',
    images: saved.image ? [saved.image] : [],
    // The snapshot has no description: the ad's own title says the most.
    excerpt: saved.title ?? '',
    is_new: false,
  }
}

function columns(count: number): string {
  return `grid grid-cols-1 gap-5 @2xl:grid-cols-2 ${count > 2 ? '@5xl:grid-cols-3' : ''}`
}

/** « Favoris » : the explorer's own cards, with the photos and the description. */
export function Favorites() {
  const query = useFavorites()
  const favorites = query.data ?? []
  const { shown, toggle } = useUnroll(favorites, SHOWN)
  // Past what one call answers, the rest is drawn from its snapshot.
  const found = useFavoriteCards(shown.slice(0, MAX_CARDS).map((f) => f.id))
  const cards = new Map(found.data?.map((c) => [c.id, c]))
  const listings = shown.map((f) => cards.get(f.id) ?? fromSnapshot(f))
  const [only] = listings
  return (
    <Section id="home-favorites" title="Favoris">
      {query.isPending || (favorites.length > 0 && found.isPending) ? (
        <SkeletonGroup label="Chargement des favoris…" className={columns(3)}>
          {[0, 1, 2].map((i) => (
            <ListingCardSkeleton key={i} />
          ))}
        </SkeletonGroup>
      ) : query.isError ? (
        <Notice>Favoris indisponibles.</Notice>
      ) : !only ? (
        <Notice>Aucun favori. Touchez le cœur d’une annonce pour la retrouver ici.</Notice>
      ) : listings.length === 1 ? (
        // Alone, it takes the whole width: photos on the left, text on the right.
        <div className="rounded-2xl border border-line bg-panel p-4 [&>article]:border-0 [&>article]:pb-0">
          <ListingCardView card={only} layout="row" />
        </div>
      ) : (
        <ul className={columns(listings.length)}>
          {listings.map((card) => (
            <li key={card.id} className="grid min-w-0">
              <ListingCardView card={card} />
            </li>
          ))}
          {toggle}
        </ul>
      )}
    </Section>
  )
}
