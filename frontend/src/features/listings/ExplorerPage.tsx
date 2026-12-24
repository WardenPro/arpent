import { AlertTriangle, SearchX } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router'
import type { ListingCard, SearchFilters } from '../../api/client'
import { useListingCards } from '../../api/chats'
import {
  pageLimit,
  parseQuery,
  searchError,
  searchRefused,
  useListingsSearch,
} from '../../api/listings'
import { formatCount, formatPpsqm, type SchoolLevel } from '../../lib/format'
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
import { CoverageLine } from '../coverage/CoverageLine'
import { ExplorerToolbar, type View } from './ExplorerToolbar'
import { FilterChips } from './FilterChips'
import { FiltersDrawer } from './FiltersDrawer'
import { ListingCardSkeleton, ListingCardView } from './ListingCardView'
import { useMapPanels } from './map/panels'
import { MapExplorer } from './MapExplorer'
import { ResultLimit } from './Pagination'
import { SaveSearchDialog } from './SaveSearchDialog'
import { SearchBox } from './SearchBox'
import { sortCards } from './sortCards'

/** `/annonces` — « Explorer les annonces » (capture 3). State is the URL. */
export function ExplorerPage() {
  const [params, setParams] = useSearchParams()
  // The map view takes the whole page; the list keeps the page's margins.
  if (params.get('vue') === 'carte') return <Explorer params={params} onParams={setParams} />
  return (
    <div className="workspace-page listings-page">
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
  // The map view's numbered page; the list view scrolls instead.
  const page = Math.min(
    Math.max(Math.trunc(Number(params.get('page'))) || 1, 1),
    pageLimit(filters.kind),
  )
  const [drawer, setDrawer] = useState(false)
  const [saving, setSaving] = useState(false)
  const picked = !!selection?.picked
  // On the picks, the order is the assistant's until another one is chosen.
  const [pickedSort, setPickedSort] = useState<Sort>('relevance')
  // The list view's infinite query; the map view runs its own, page by page.
  const search = useListingsSearch(filters, view === 'list')
  const cards = useListingCards(selection?.ids ?? [])
  // « Zones comparables » and « Fiche bâtiment », over the map view.
  const panels = useMapPanels(filters.kind === 'for_rent', filters.furnished ?? undefined)

  // A new search starts at page 1, whatever the view.
  const go = (next: SearchFilters, nextView: View = view, nextPage = 1) => {
    const p = paramsFromFilters(next)
    if (nextView === 'map') p.set('vue', 'carte')
    if (nextView === 'map' && nextPage > 1) p.set('page', String(nextPage))
    // A new search leaves the picks for the results it asks for, and so does
    // the map: it pins the whole search, not a hand-picked few.
    if (next !== filters || nextView === 'map') selection?.onPicked(false)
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
  // A saved search is what is searched and how it is shown, not which page was open.
  const saved = new URLSearchParams(params)
  saved.delete('page')
  // Nor a filter of the rentals left in the address of a sale.
  if (filters.furnished == null) saved.delete('furnished')

  const dialogs = (
    <>
      {saving && (
        <SaveSearchDialog
          query={saved.toString()}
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
    </>
  )

  if (view === 'map') {
    const map = (
      <MapExplorer
        filters={filters}
        page={page}
        onFilters={(next) => go(next)}
        onPage={(n) => go(filters, 'map', n)}
        onView={(v) => go(filters, v)}
        onSearch={onSearch}
        onReset={() => go({})}
        onSave={() => setSaving(true)}
        onOpenFilters={() => setDrawer(true)}
        slots={panels}
      />
    )
    if (!selection) {
      return (
        <>
          <h1 className="sr-only">Explorer les annonces</h1>
          {map}
          {dialogs}
        </>
      )
    }
    // The split view: the map in a frame of its own, the picks one click away.
    return (
      <div className="flex flex-col gap-3">
        <Heading className="sr-only">Explorer les annonces</Heading>
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-panel px-4 py-2.5 text-sm">
          <span>Toutes les annonces de sa recherche</span>
          <button
            type="button"
            onClick={() => {
              go(filters, 'list')
              selection.onPicked(true)
            }}
            className="rounded-md border border-line px-3 py-1 hover:bg-panel-hover"
          >
            Revenir à sa sélection
          </button>
        </div>
        <div className="h-[75vh] overflow-hidden rounded-xl border border-line">{map}</div>
        {dialogs}
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-4">
      <header className="flex flex-col gap-1">
        <Heading className="text-2xl font-semibold tracking-tight">Explorer les annonces</Heading>
        {!picked && first?.median_ppsqm != null && (
          <p className="text-sm text-muted">
            Médiane de la sélection : {formatPpsqm(first.median_ppsqm, filters.kind)}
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
      {!picked && filters.city && filters.kind !== 'car' && (
        <CoverageLine city={filters.city} kind={filters.kind ?? 'for_sale'} />
      )}
      {!picked && <ResultLimit result={first} />}
      <Results
        state={picked ? cards : search}
        more={picked ? undefined : search}
        listings={listings}
        rows={!!selection}
        onClear={() => go(clearFilters(filters))}
        onReset={() => go({})}
        schoolLevel={filters.school_level}
      />
      {dialogs}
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
  rows: boolean
  onClear: () => void
  /** Back to every sale: the way out of a search the server refuses. */
  onReset: () => void
  /** The school level searched for: the cards show its distance. */
  schoolLevel?: SchoolLevel | null
}

function Results({
  state: search,
  more,
  listings,
  rows,
  onClear,
  onReset,
  schoolLevel,
}: ResultsProps) {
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
    const refused = searchRefused(search.error)
    return (
      <State icon={<AlertTriangle size={28} />} title={searchError(search.error)}>
        <button
          type="button"
          onClick={refused ? onReset : () => void search.refetch()}
          className="text-accent-fg hover:underline"
        >
          {refused ? 'Voir les biens en vente' : 'Réessayer'}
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
            <ListingCardView card={card} layout={rows ? 'row' : 'card'} schoolLevel={schoolLevel} />
          </li>
        ))}
      </ul>
      {more && <LoadMore search={more} />}
    </>
  )
}

const GRID =
  // Stryker disable next-line StringLiteral: layout classes only, the cards and their links stay the same
  'grid grid-cols-1 gap-5 @2xl/workspace:grid-cols-2 @6xl/workspace:grid-cols-3 [&>li>article]:w-full'
/** The split view: one ad per row, laid out by the panel's width, not the screen's. */
const ROWS = '@container flex flex-col gap-6 [&>li>article]:w-full'

/** Infinite scroll, with a real button as the fallback and for keyboards. */
function LoadMore({ search }: { search: Search }) {
  const sentinel = useRef<HTMLDivElement>(null)
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = search

  useEffect(() => {
    const el = sentinel.current
    if (!el || !hasNextPage || typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting) && !isFetchingNextPage) void fetchNextPage()
      },
      { rootMargin: '600px' },
    )
    io.observe(el)
    return () => io.disconnect()
  }, [hasNextPage, isFetchingNextPage, fetchNextPage])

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
      className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-line px-4 py-16 text-center"
    >
      <span className="text-muted">{icon}</span>
      <p className="font-medium">{title}</p>
      {children}
    </div>
  )
}
