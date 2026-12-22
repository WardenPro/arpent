import { BellRing } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { useSearches } from '../../api/account'
import type { SavedSearch } from '../../api/client'
import { useListingsPreview } from '../../api/listings'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { formatCount } from '../../lib/format'
import { listingsUrl } from '../../lib/nav'
import { chipsFromFilters, DEFAULT_KIND, filtersFromParams } from '../../lib/searchParams'
import { useNarrowScreen } from '../../lib/useNarrowScreen'
import { AdTile } from './Ads'
import { Pager } from './Pager'
import { Notice, Section, SWIPE } from './Section'
import { usePages } from './usePages'

const TITLE = 'Vos recherches'
const ID = 'home-searches'
const SHOWN = 3
const KINDS = { for_sale: 'Vente', for_rent: 'Location', car: 'Voiture' }
// Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
const TILES = 'grid min-h-0 flex-1 grid-cols-3 grid-rows-[minmax(0,1fr)] gap-4'

function TilesSkeleton({ label }: { label: string }) {
  const phone = useNarrowScreen()
  return (
    <SkeletonGroup label={label} className={phone ? SWIPE : TILES}>
      {[0, 1, 2].map((i) => (
        <div key={i} className="flex flex-col gap-2">
          <Skeleton className="aspect-[4/3] @5xl:aspect-auto @5xl:flex-1" />
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-4 w-4/5" />
        </div>
      ))}
    </SkeletonGroup>
  )
}

/** The saved searches, one button each: the one picked runs, the others wait. */
function Tabs({
  searches,
  picked,
  onPick,
}: {
  searches: SavedSearch[]
  picked: string
  onPick: (id: string) => void
}) {
  return (
    <div
      role="group"
      aria-label="Choisir une recherche"
      className="flex min-w-0 flex-1 gap-2 overflow-x-auto p-0.5"
    >
      {searches.map((s) => (
        <button
          key={s.id}
          type="button"
          aria-pressed={s.id === picked}
          onClick={() => onPick(s.id)}
          className="flex h-9 max-w-64 shrink-0 items-center gap-2 rounded-full border border-line px-4 text-sm hover:bg-panel-hover aria-pressed:border-accent aria-pressed:bg-accent aria-pressed:text-black"
        >
          <span className="truncate">{s.name}</span>
          {(s.alert_new || s.alert_price_drop) && (
            <span role="img" aria-label="Alertes actives" title="Alertes actives">
              <BellRing size={13} />
            </span>
          )}
        </button>
      ))}
    </div>
  )
}

/** The picked search: its criteria, how many ads it finds and the first of them. */
function Results({
  searches,
  search,
  onPick,
}: {
  searches: SavedSearch[]
  search: SavedSearch
  onPick: (id: string) => void
}) {
  const filters = filtersFromParams(new URLSearchParams(search.query))
  const found = useListingsPreview(filters)
  const phone = useNarrowScreen()
  // Stryker disable next-line ArrayDeclaration: nothing reads the ads before they are loaded
  const ads = found.data?.listings ?? []
  const pages = usePages(ads, phone ? ads.length : SHOWN)
  const criteria = [
    KINDS[filters.kind ?? DEFAULT_KIND],
    ...chipsFromFilters(filters).map((c) => c.label),
  ]
  return (
    <Section
      id={ID}
      title={TITLE}
      steer={
        <>
          <Tabs searches={searches} picked={search.id} onPick={onPick} />
          <Pager what={TITLE} {...pages} />
        </>
      }
    >
      <div className="mb-3 flex items-baseline justify-between gap-4 text-sm">
        <p className="min-w-0 truncate text-muted">{criteria.join(' · ')}</p>
        <Link
          to={listingsUrl(search.query)}
          className="shrink-0 text-accent-fg underline-offset-2 hover:underline"
        >
          {found.data?.total
            ? `Voir ${formatCount(found.data.total, 'annonce', 'annonces')}`
            : 'Ouvrir la recherche'}
        </Link>
      </div>
      {found.isPending ? (
        <TilesSkeleton label={`Chargement des annonces de ${search.name}…`} />
      ) : found.isError ? (
        <Notice>Annonces indisponibles.</Notice>
      ) : pages.shown.length === 0 ? (
        <Notice>Aucune annonce pour l’instant.</Notice>
      ) : (
        <div className={phone ? SWIPE : TILES}>
          {pages.shown.map((card) => (
            <AdTile key={card.id} card={card} />
          ))}
        </div>
      )}
    </Section>
  )
}

/** « Vos recherches » : one at a time, with the photos of what it finds: turned three by three, swiped on a phone. */
export function Searches() {
  const query = useSearches()
  // Stryker disable next-line StringLiteral: no search has either for id
  const [picked, setPicked] = useState('')
  const searches = query.data ?? []
  const search = searches.find((s) => s.id === picked) ?? searches[0]
  // Keyed, so another search starts on its first page.
  if (search)
    return <Results key={search.id} searches={searches} search={search} onPick={setPicked} />
  return (
    <Section id={ID} title={TITLE}>
      {query.isPending ? (
        <TilesSkeleton label="Chargement des recherches…" />
      ) : query.isError ? (
        <Notice>Recherches indisponibles.</Notice>
      ) : (
        <Notice>
          Sauvegardez une recherche depuis{' '}
          <Link to="/annonces" className="text-accent-fg underline">
            les annonces
          </Link>{' '}
          : ses biens s’afficheront ici.
        </Notice>
      )}
    </Section>
  )
}
