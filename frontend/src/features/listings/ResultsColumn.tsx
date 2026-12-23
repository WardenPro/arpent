import { ChevronDown, ChevronUp, PanelLeftClose, SearchX, X } from 'lucide-react'
import { useEffect, useRef, type RefObject } from 'react'
import type { ListingCard, SearchPage } from '../../api/client'
import { lastPage } from '../../api/listings'
import { Select } from '../../components/Select'
import { formatCount, type SchoolLevel } from '../../lib/format'
import { SORT_LABELS, type Sort } from '../../lib/searchParams'
import { CompactCard } from './CompactCard'
import { Pagination, ResultLimit } from './Pagination'

interface Props {
  result?: SearchPage
  page: number
  /** Nothing to show yet: the first page is on its way. */
  loading: boolean
  /** A new page or a new filter loads over the rows on screen. */
  busy: boolean
  error: string | null
  /** The server refuses this search as such: `onRetry` then leaves it for every sale. */
  refused: boolean
  onRetry: () => void
  onClearFilters: () => void
  sort: Sort
  onSort: (sort: Sort) => void
  onPage: (page: number) => void
  highlighted: string | null
  selected: string[]
  onHover: (id: string | null) => void
  /** The ads picked on the map that this page does not list, fetched apart. */
  featured: ListingCard[]
  onClearSelection: () => void
  /** Folded away on a wide screen (the map takes the room); still the drawer on a phone. */
  collapsed: boolean
  onCollapse: () => void
  /** Phone: the drawer is pulled up over the map. */
  drawerOpen: boolean
  onDrawer: (open: boolean) => void
  /** The school level searched for: the rows show its distance. */
  schoolLevel?: SchoolLevel | null
}

/**
 * The map view's column (« 184 biens », the rows, « ‹ 1 2 … 7 › »). On a wide
 * screen a column left of the map, which folds away; on a phone a drawer at
 * the bottom of the map, its header always showing, pulled up for the rows.
 */
export function ResultsColumn(p: Props) {
  const rows = useRef(new Map<string, HTMLElement>())
  const list = useRef<HTMLDivElement>(null)

  // A pin clicked on the map: its row scrolls into view.
  const only = p.selected.length === 1 ? p.selected[0] : null
  useEffect(() => {
    if (!only) return
    rows.current.get(only)?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }, [only])

  // A new page starts at its top.
  useEffect(() => {
    list.current?.scrollTo?.({ top: 0 })
  }, [p.page])

  const count = p.result ? formatCount(p.result.total, 'bien', 'biens') : ''
  return (
    <aside
      aria-label="Liste des annonces"
      data-open={p.drawerOpen}
      className={
        'flex flex-col bg-bg md:h-full md:w-[450px] md:shrink-0 md:border-r md:border-line ' +
        // Phone: a sheet over the bottom of the map, its header peeking out when closed.
        'max-md:absolute max-md:inset-x-0 max-md:bottom-0 max-md:z-20 max-md:h-[75%] max-md:rounded-t-2xl max-md:border-t max-md:border-line max-md:shadow-[0_-8px_24px_rgba(0,0,0,0.25)] max-md:transition-transform max-md:duration-200 ' +
        (p.drawerOpen ? '' : 'max-md:translate-y-[calc(100%-4.25rem)] ') +
        (p.collapsed ? 'md:hidden' : '')
      }
    >
      <header className="flex items-center gap-2 border-b border-line px-4 py-3">
        <button
          type="button"
          onClick={() => p.onDrawer(!p.drawerOpen)}
          aria-expanded={p.drawerOpen}
          aria-controls="results-rows"
          aria-label={p.drawerOpen ? 'Abaisser la liste' : 'Afficher la liste'}
          className="-my-1 rounded-md p-1 text-muted hover:bg-panel-hover md:hidden"
        >
          {p.drawerOpen ? <ChevronDown size={18} /> : <ChevronUp size={18} />}
        </button>
        <h2 aria-live="polite" className="text-base font-semibold">
          {count}
        </h2>
        <label className="sr-only" htmlFor="map-sort">
          Trier par
        </label>
        <Select
          id="map-sort"
          value={p.sort}
          onChange={(e) => p.onSort(e.target.value as Sort)}
          className="ml-auto rounded-md border border-line bg-panel px-2 py-1 text-sm"
        >
          {Object.entries(SORT_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
        <button
          type="button"
          onClick={p.onCollapse}
          aria-label="Replier la liste"
          title="Replier la liste"
          className="hidden rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg md:block"
        >
          <PanelLeftClose size={18} />
        </button>
      </header>
      <div
        ref={list}
        id="results-rows"
        className="min-h-0 flex-1 overflow-y-auto px-2 py-2"
        aria-busy={p.busy}
      >
        <ResultLimit result={p.result} />
        {p.featured.length > 0 && (
          <section
            aria-label="Sélection sur la carte"
            className="mb-2 rounded-xl border border-line"
          >
            <div className="flex items-center justify-between px-3 pt-2 text-xs font-medium text-muted uppercase">
              Sélection sur la carte
              <button
                type="button"
                onClick={p.onClearSelection}
                aria-label="Retirer la sélection"
                className="rounded p-0.5 hover:bg-panel-hover hover:text-fg"
              >
                <X size={14} />
              </button>
            </div>
            <ul>
              {p.featured.map((card) => (
                <li key={card.id}>
                  <CompactCard
                    card={card}
                    active={card.id === p.highlighted}
                    selected
                    onHover={p.onHover}
                    schoolLevel={p.schoolLevel}
                  />
                </li>
              ))}
            </ul>
          </section>
        )}
        <Rows {...p} rows={rows} />
      </div>
      <Pagination page={p.page} pages={p.result ? lastPage(p.result) : 0} onPage={p.onPage} />
    </aside>
  )
}

function Rows(p: Props & { rows: RefObject<Map<string, HTMLElement>> }) {
  if (p.loading)
    return (
      <ul aria-label="Chargement des annonces" aria-busy="true" className="space-y-1">
        {Array.from({ length: 6 }, (_, i) => (
          <li key={i} className="flex animate-pulse gap-3 p-2">
            <div className="h-[85px] w-[110px] rounded-lg bg-panel-hover" />
            <div className="flex-1 space-y-2 py-2">
              <div className="h-4 w-1/2 rounded bg-panel-hover" />
              <div className="h-3 w-2/3 rounded bg-panel-hover" />
            </div>
          </li>
        ))}
      </ul>
    )
  if (p.error)
    return (
      <div role="status" className="flex flex-col items-center gap-2 py-12 text-center text-sm">
        <p className="font-medium">{p.error}</p>
        <button type="button" onClick={p.onRetry} className="text-accent-fg hover:underline">
          {p.refused ? 'Voir les biens en vente' : 'Réessayer'}
        </button>
      </div>
    )
  if (!p.result?.listings.length)
    return (
      <div role="status" className="flex flex-col items-center gap-2 py-12 text-center text-sm">
        <SearchX size={24} className="text-muted" aria-hidden />
        <p className="font-medium">Aucune annonce ne correspond</p>
        <button type="button" onClick={p.onClearFilters} className="text-accent-fg hover:underline">
          Retirer les filtres
        </button>
      </div>
    )
  return (
    <ul aria-label="Annonces" className="space-y-1">
      {p.result.listings.map((card) => (
        <li key={card.id}>
          <CompactCard
            ref={(el) => {
              if (el) p.rows.current.set(card.id, el)
              else p.rows.current.delete(card.id)
            }}
            card={card}
            active={card.id === p.highlighted || p.selected.includes(card.id)}
            selected={p.selected.includes(card.id)}
            onHover={p.onHover}
            schoolLevel={p.schoolLevel}
          />
        </li>
      ))}
    </ul>
  )
}
