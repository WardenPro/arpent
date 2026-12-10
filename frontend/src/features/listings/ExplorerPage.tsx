import { AlertTriangle, SearchX } from 'lucide-react'
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router'
import { ApiError, type ListingCard, type SearchFilters } from '../../api/client'
import { parseQuery, useListingsSearch } from '../../api/listings'
import { MapSkeleton } from '../../components/MapSkeleton'
import { formatPpsqm } from '../../lib/format'
import {
  applyParsed,
  chipsFromFilters,
  clearFilters,
  DEFAULT_SORT,
  drawerCount,
  filtersFromParams,
  paramsFromFilters,
  removeChip,
} from '../../lib/searchParams'
import { ExplorerToolbar, type View } from './ExplorerToolbar'
import { FilterChips } from './FilterChips'
import { FiltersDrawer } from './FiltersDrawer'
import { ListingCardSkeleton, ListingCardView } from './ListingCardView'
import { SaveSearchDialog } from './SaveSearchDialog'
import { SearchBox } from './SearchBox'

const ResultsMap = lazy(() => import('./ResultsMap'))

/** `/annonces` — « Explorer les annonces » (capture 3). State is the URL. */
export function ExplorerPage() {
  const [params, setParams] = useSearchParams()
  const filters = useMemo(() => filtersFromParams(params), [params])
  const view: View = params.get('vue') === 'carte' ? 'map' : 'list'
  const [drawer, setDrawer] = useState(false)
  const [saving, setSaving] = useState(false)
  const search = useListingsSearch(filters)

  const go = (next: SearchFilters, nextView: View = view) => {
    const p = paramsFromFilters(next)
    if (nextView === 'map') p.set('vue', 'carte')
    setParams(p)
  }

  const onSearch = async (text: string) => {
    try {
      const parsed = await parseQuery(text)
      go(applyParsed(filters, parsed.filters))
    } catch {
      // The parser needs DVF for town names; without it, still search the words.
      go({ ...clearFilters(filters), q: text })
    }
  }

  const first = search.data?.pages[0]
  const listings = useMemo(() => search.data?.pages.flatMap((p) => p.listings) ?? [], [search.data])
  const chips = chipsFromFilters(filters)

  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-4 px-4 pt-14 pb-6 sm:px-8 md:pt-6">
      <header className="flex flex-col gap-1">
        <h1 className="text-2xl font-semibold tracking-tight">Explorer les annonces</h1>
        {first?.median_ppsqm != null && (
          <p className="text-sm text-muted">
            Médiane de la sélection : {formatPpsqm(first.median_ppsqm)}
          </p>
        )}
      </header>
      <SearchBox onSearch={onSearch} />
      <FilterChips
        chips={chips}
        onRemove={(c) => go(removeChip(filters, c))}
        onClear={() => go(clearFilters(filters))}
      />
      <ExplorerToolbar
        total={first?.total ?? null}
        mode={filters.kind === 'for_rent' ? 'for_rent' : 'for_sale'}
        sort={filters.sort ?? DEFAULT_SORT}
        view={view}
        filterCount={drawerCount(filters)}
        onMode={(kind) => go({ ...filters, kind })}
        onSort={(sort) => go({ ...filters, sort })}
        onView={(v) => go(filters, v)}
        onFilters={() => setDrawer(true)}
        onReset={() => go({})}
        onSave={() => setSaving(true)}
      />
      {first?.ranked_within != null && first.total > first.ranked_within && (
        <p className="text-xs text-muted">
          Tri calculé sur les {first.ranked_within} annonces les plus récentes de la sélection.
        </p>
      )}
      <Results
        search={search}
        listings={listings}
        view={view}
        onClear={() => go(clearFilters(filters))}
      />
      {saving && (
        <SaveSearchDialog
          query={params.toString()}
          suggestedName={chips.map((c) => c.label).join(' · ') || 'Toutes les annonces'}
          onClose={() => setSaving(false)}
        />
      )}
      {drawer && (
        <FiltersDrawer
          filters={filters}
          onApply={(next) => {
            setDrawer(false)
            go(next)
          }}
          onClose={() => setDrawer(false)}
        />
      )}
    </div>
  )
}

interface ResultsProps {
  search: ReturnType<typeof useListingsSearch>
  listings: ListingCard[]
  view: View
  onClear: () => void
}

function Results({ search, listings, view, onClear }: ResultsProps) {
  if (search.isPending) {
    return (
      <div className={GRID} aria-busy="true" aria-label="Chargement des annonces">
        {Array.from({ length: 6 }, (_, i) => (
          <ListingCardSkeleton key={i} />
        ))}
      </div>
    )
  }
  if (search.isError) {
    const unavailable = search.error instanceof ApiError && search.error.status === 503
    return (
      <State
        icon={<AlertTriangle size={28} />}
        title={unavailable ? 'Données indisponibles' : 'La recherche a échoué'}
      >
        <button
          type="button"
          onClick={() => void search.refetch()}
          className="text-accent-fg hover:underline"
        >
          Réessayer
        </button>
      </State>
    )
  }
  if (listings.length === 0) {
    return (
      <State icon={<SearchX size={28} />} title="Aucune annonce ne correspond">
        <button type="button" onClick={onClear} className="text-accent-fg hover:underline">
          Retirer les filtres
        </button>
      </State>
    )
  }
  if (view === 'map') {
    const total = search.data?.pages[0]?.total ?? listings.length
    return (
      <>
        <Suspense fallback={<MapSkeleton className="h-[480px] rounded-xl" />}>
          <div className="h-[70vh]">
            <ResultsMap listings={listings} />
          </div>
        </Suspense>
        {/* The map pins every page loaded; the next one is the reader's call. */}
        {total > listings.length && (
          <p className="text-center text-sm text-muted">
            {count.format(listings.length)} annonces chargées sur {count.format(total)}.
          </p>
        )}
        <LoadMore search={search} auto={false} />
      </>
    )
  }
  return (
    <>
      {/* Busy while a new filter loads over the previous results (kept on screen). */}
      <ul
        className={GRID}
        aria-label="Annonces"
        aria-busy={search.isFetching && !search.isFetchingNextPage}
      >
        {listings.map((card) => (
          <li key={card.id} className="flex">
            <ListingCardView card={card} />
          </li>
        ))}
      </ul>
      <LoadMore search={search} />
    </>
  )
}

const count = new Intl.NumberFormat('fr-FR')

const GRID = 'grid grid-cols-1 gap-4 md:grid-cols-2 2xl:grid-cols-3 [&>li>article]:w-full'

/**
 * Infinite scroll, with a real button as the fallback and for keyboards.
 * `auto={false}` under the map: its sentinel would always be in view there,
 * and would page through every result on its own.
 */
function LoadMore({ search, auto = true }: { search: ResultsProps['search']; auto?: boolean }) {
  const sentinel = useRef<HTMLDivElement>(null)
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = search

  useEffect(() => {
    const el = sentinel.current
    if (!auto || !el || !hasNextPage || typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting) && !isFetchingNextPage) void fetchNextPage()
      },
      { rootMargin: '600px' },
    )
    io.observe(el)
    return () => io.disconnect()
  }, [auto, hasNextPage, isFetchingNextPage, fetchNextPage])

  if (!hasNextPage) return null
  return (
    <div ref={sentinel} className="flex justify-center py-4">
      <button
        type="button"
        onClick={() => void fetchNextPage()}
        disabled={isFetchingNextPage}
        className="rounded-md border border-line px-4 py-2 text-sm hover:bg-panel-hover disabled:opacity-60"
      >
        {isFetchingNextPage ? 'Chargement…' : 'Afficher plus'}
      </button>
    </div>
  )
}

function State({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <div
      role="status"
      className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-line py-16 text-center"
    >
      <span className="text-muted">{icon}</span>
      <p className="font-medium">{title}</p>
      {children}
    </div>
  )
}
