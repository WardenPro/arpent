import { AlertTriangle, SearchX } from 'lucide-react'
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router'
import { ApiError, type ListingCard, type SearchFilters } from '../../api/client'
import { useListingCards } from '../../api/chats'
import { parseQuery, useListingsSearch } from '../../api/listings'
import { MapSkeleton } from '../../components/MapSkeleton'
import { formatCount, formatPpsqm } from '../../lib/format'
import {
  applyParsed,
  chipsFromFilters,
  clearFilters,
  DEFAULT_SORT,
  drawerCount,
  filtersFromParams,
  paramsFromFilters,
  removeChip,
  type Sort,
} from '../../lib/searchParams'
import { ExplorerToolbar, type View } from './ExplorerToolbar'
import { FilterChips } from './FilterChips'
import { FiltersDrawer } from './FiltersDrawer'
import { ListingCardSkeleton, ListingCardView } from './ListingCardView'
import { SaveSearchDialog } from './SaveSearchDialog'
import { SearchBox } from './SearchBox'
import { sortCards } from './sortCards'

const ResultsMap = lazy(() => import('./ResultsMap'))

/** `/annonces` — « Explorer les annonces » (capture 3). State is the URL. */
export function ExplorerPage() {
  const [params, setParams] = useSearchParams()
  return (
    <div className="mx-auto max-w-7xl px-4 pt-14 pb-6 sm:px-8 md:pt-6">
      <Explorer params={params} onParams={setParams} />
    </div>
  )
}

/** The assistant's picks, shown first in the split view. */
export interface Selection {
  ids: string[]
  /** On the picks (true) or on the whole search they came from (false). */
  picked: boolean
  onPicked: (picked: boolean) => void
}

interface ExplorerProps {
  params: URLSearchParams
  onParams: (params: URLSearchParams) => void
  /** Set in the split view: the picks come first, the ads are laid out in rows. */
  selection?: Selection
}

/**
 * The explorer itself: search box, chips, toolbar and results. The page keeps
 * its state in the URL; the split view (`chat/SplitPanel`) keeps its own, so
 * a search on the right never navigates the conversation away.
 */
export function Explorer({ params, onParams, selection }: ExplorerProps) {
  const filters = useMemo(() => filtersFromParams(params), [params])
  const view: View = params.get('vue') === 'carte' ? 'map' : 'list'
  const [drawer, setDrawer] = useState(false)
  const [saving, setSaving] = useState(false)
  const picked = !!selection?.picked
  // On the picks, the order is the assistant's until another one is chosen.
  const [pickedSort, setPickedSort] = useState<Sort>('relevance')
  const search = useListingsSearch(filters)
  const cards = useListingCards(selection?.ids ?? [])

  const go = (next: SearchFilters, nextView: View = view) => {
    const p = paramsFromFilters(next)
    if (nextView === 'map') p.set('vue', 'carte')
    // A new search leaves the picks for the results it asks for.
    if (next !== filters) selection?.onPicked(false)
    onParams(p)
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
  const found = useMemo(() => search.data?.pages.flatMap((p) => p.listings) ?? [], [search.data])
  const chosen = useMemo(() => sortCards(cards.data ?? [], pickedSort), [cards.data, pickedSort])
  const listings = picked ? chosen : found
  const chips = chipsFromFilters(filters)
  const Heading = selection ? 'h2' : 'h1'

  return (
    <div className="flex flex-col gap-4">
      <header className="flex flex-col gap-1">
        <Heading className="text-2xl font-semibold tracking-tight">Explorer les annonces</Heading>
        {!picked && first?.median_ppsqm != null && (
          <p className="text-sm text-muted">
            Médiane de la sélection : {formatPpsqm(first.median_ppsqm)}
          </p>
        )}
      </header>
      <SearchBox onSearch={onSearch} />
      {selection && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-panel px-4 py-2.5 text-sm">
          <span>
            {picked
              ? `${formatCount(selection.ids.length, 'annonce choisie', 'annonces choisies')} par l’assistant`
              : 'Toutes les annonces de sa recherche'}
          </span>
          <button
            type="button"
            onClick={() => selection.onPicked(!picked)}
            className="rounded-md border border-line px-3 py-1 hover:bg-panel-hover"
          >
            {picked ? 'Voir toutes les annonces' : 'Revenir à sa sélection'}
          </button>
        </div>
      )}
      {!picked && (
        <FilterChips
          chips={chips}
          onRemove={(c) => go(removeChip(filters, c))}
          onClear={() => go(clearFilters(filters))}
        />
      )}
      <ExplorerToolbar
        total={picked ? selection.ids.length : (first?.total ?? null)}
        mode={filters.kind === 'for_rent' ? 'for_rent' : 'for_sale'}
        sort={picked ? pickedSort : (filters.sort ?? DEFAULT_SORT)}
        view={view}
        filterCount={drawerCount(filters)}
        onMode={(kind) => go({ ...filters, kind })}
        onSort={(sort) => (picked ? setPickedSort(sort) : go({ ...filters, sort }))}
        onView={(v) => go(filters, v)}
        onFilters={() => setDrawer(true)}
        onReset={() => go({})}
        onSave={() => setSaving(true)}
      />
      {!picked && first?.ranked_within != null && first.total > first.ranked_within && (
        <p className="text-xs text-muted">
          Tri calculé sur les {first.ranked_within} annonces les plus récentes de la sélection.
        </p>
      )}
      <Results
        state={picked ? cards : search}
        more={picked ? undefined : search}
        listings={listings}
        view={view}
        rows={!!selection}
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

type Search = ReturnType<typeof useListingsSearch>

interface ResultsProps {
  state: {
    isPending: boolean
    isError: boolean
    error: Error | null
    isFetching: boolean
    refetch: () => Promise<unknown>
  }
  /** The search being paged through; none for the picks, loaded at once. */
  more?: Search
  listings: ListingCard[]
  view: View
  rows: boolean
  onClear: () => void
}

function Results({ state: search, more, listings, view, rows, onClear }: ResultsProps) {
  const grid = rows ? ROWS : GRID
  if (search.isPending) {
    return (
      <div className={grid} aria-busy="true" aria-label="Chargement des annonces">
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
    // The picks are all loaded at once: only the search has more to load.
    const total = more?.data?.pages[0]?.total ?? listings.length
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
        {more && <LoadMore search={more} auto={false} />}
      </>
    )
  }
  return (
    <>
      {/* Busy while a new filter loads over the previous results (kept on screen). */}
      <ul
        className={grid}
        aria-label="Annonces"
        aria-busy={search.isFetching && !more?.isFetchingNextPage}
      >
        {listings.map((card) => (
          <li key={card.id} className="flex">
            <ListingCardView card={card} layout={rows ? 'row' : 'card'} />
          </li>
        ))}
      </ul>
      {more && <LoadMore search={more} />}
    </>
  )
}

const count = new Intl.NumberFormat('fr-FR')

const GRID = 'grid grid-cols-1 gap-4 md:grid-cols-2 2xl:grid-cols-3 [&>li>article]:w-full'
/** The split view: one ad per row, laid out by the panel's width, not the screen's. */
const ROWS = '@container flex flex-col gap-6 [&>li>article]:w-full'

/**
 * Infinite scroll, with a real button as the fallback and for keyboards.
 * `auto={false}` under the map: its sentinel would always be in view there,
 * and would page through every result on its own.
 */
function LoadMore({ search, auto = true }: { search: Search; auto?: boolean }) {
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
