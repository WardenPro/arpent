import { Link } from 'react-router'
import { cardOf, useFavorites } from '../../api/account'
import { MAX_CARDS, useFavoriteCards } from '../../api/listings'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { useNarrowScreen } from '../../lib/useNarrowScreen'
import { FAVORITES_PAGE } from '../../lib/nav'
import { AdRow, AdTile } from './Ads'
import { Pager } from './Pager'
import { Notice, Section, SWIPE } from './Section'
import { usePages } from './usePages'

const TITLE = 'Favoris'
const SHOWN = 2
// Two rows of the same height; alone, a favourite takes the whole block.
// Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
const ROWS = 'grid min-h-0 flex-1 grid-cols-1 gap-4 @5xl:auto-rows-[minmax(0,1fr)]'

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
    <Section
      id="home-favorites"
      title={TITLE}
      steer={
        <>
          {favorites.length > 0 && (
            <Link
              to={FAVORITES_PAGE}
              className="text-sm text-muted underline-offset-2 hover:text-fg hover:underline"
            >
              Suivre et comparer
            </Link>
          )}
          <Pager what={TITLE} {...pages} />
        </>
      }
    >
      {query.isPending || (favorites.length > 0 && found.isPending) ? (
        <SkeletonGroup label="Chargement des favoris…" className={ROWS}>
          {[0, 1].map((i) => (
            <div key={i} className="flex min-h-32 gap-4 @5xl:min-h-0">
              <Skeleton className="w-2/5" />
              <div className="flex-1 space-y-2">
                <Skeleton className="h-4 w-1/2" />
                <Skeleton className="h-4 w-4/5" />
              </div>
            </div>
          ))}
        </SkeletonGroup>
      ) : query.isError ? (
        <Notice>Favoris indisponibles.</Notice>
      ) : favorites.length === 0 ? (
        <Notice>Aucun favori. Touchez le cœur d’une annonce pour la retrouver ici.</Notice>
      ) : (
        <div className={phone ? SWIPE : ROWS}>
          {pages.shown.map((f) => {
            const card = cards.get(f.id) ?? cardOf(f)
            return phone ? (
              <AdTile key={f.id} card={card} described kept={f.price} />
            ) : (
              <AdRow
                key={f.id}
                card={card}
                alone={pages.shown.length === 1}
                kept={f.price}
                checkedAt={f.checked_at}
              />
            )
          })}
        </div>
      )}
    </Section>
  )
}
