import { BellRing } from 'lucide-react'
import { Link } from 'react-router'
import { useSearches } from '../../api/account'
import type { SavedSearch } from '../../api/client'
import { useListingsPreview } from '../../api/listings'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { useUnroll } from '../../components/useUnroll'
import { formatCount } from '../../lib/format'
import { listingsUrl } from '../../lib/nav'
import { chipsFromFilters, DEFAULT_KIND, filtersFromParams } from '../../lib/searchParams'
import { ListingTile } from './ListingTile'
import { MORE, Notice, Section } from './Section'

/** Each one runs its search: the others wait behind « Voir plus ». */
const SHOWN = 3
const KINDS = { for_sale: 'Vente', for_rent: 'Location', car: 'Voiture' }
const TILES = 'grid grid-cols-2 gap-x-4 gap-y-6 @3xl:grid-cols-4'

function TilesSkeleton({ label }: { label: string }) {
  return (
    <SkeletonGroup label={label} className={TILES}>
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="space-y-2">
          <Skeleton className="aspect-[4/3] w-full" />
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-4 w-4/5" />
        </div>
      ))}
    </SkeletonGroup>
  )
}

/** One saved search: its criteria, how many ads it finds and the first of them. */
function SearchRow({ search }: { search: SavedSearch }) {
  const filters = filtersFromParams(new URLSearchParams(search.query))
  const found = useListingsPreview(filters)
  const url = listingsUrl(search.query)
  const criteria = [
    KINDS[filters.kind ?? DEFAULT_KIND],
    ...chipsFromFilters(filters).map((c) => c.label),
  ]
  const alerts = search.alert_new || search.alert_price_drop
  return (
    <li className="rounded-2xl border border-line bg-panel p-5 @lg:p-6">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 font-semibold tracking-tight">
            <Link to={url} className="min-w-0 truncate hover:underline">
              {search.name}
            </Link>
            {alerts && (
              <span role="img" aria-label="Alertes actives" title="Alertes actives">
                <BellRing size={14} className="text-accent-fg" />
              </span>
            )}
          </h3>
          <p className="mt-1 text-sm text-muted">{criteria.join(' · ')}</p>
        </div>
        {!!found.data?.total && (
          <Link
            to={url}
            className="rounded-full border border-line px-4 py-2 text-sm hover:bg-panel-hover"
          >
            Voir {formatCount(found.data.total, 'annonce', 'annonces')}
          </Link>
        )}
      </div>
      {found.isPending ? (
        <TilesSkeleton label={`Chargement des annonces de ${search.name}…`} />
      ) : found.isError ? (
        <p className="text-sm text-muted">Annonces indisponibles.</p>
      ) : found.data.listings.length === 0 ? (
        <p className="text-sm text-muted">Aucune annonce pour l’instant.</p>
      ) : (
        <div className={TILES}>
          {found.data.listings.map((card) => (
            <ListingTile key={card.id} card={card} />
          ))}
        </div>
      )}
    </li>
  )
}

/** « Vos recherches » : each with its first ads, photos included. */
export function Searches() {
  const query = useSearches()
  const { shown, toggle } = useUnroll(query.data ?? [], SHOWN)
  return (
    <Section
      id="home-searches"
      title="Vos recherches"
      more={
        <Link to="/notifications" className={MORE}>
          Gérer les alertes
        </Link>
      }
    >
      {query.isPending ? (
        <TilesSkeleton label="Chargement des recherches…" />
      ) : query.isError ? (
        <Notice>Recherches indisponibles.</Notice>
      ) : shown.length === 0 ? (
        <Notice>
          Sauvegardez une recherche depuis{' '}
          <Link to="/annonces" className="text-accent-fg underline">
            les annonces
          </Link>{' '}
          : ses biens s’afficheront ici.
        </Notice>
      ) : (
        <ul className="space-y-5">
          {shown.map((s) => (
            <SearchRow key={s.id} search={s} />
          ))}
          {toggle}
        </ul>
      )}
    </Section>
  )
}
