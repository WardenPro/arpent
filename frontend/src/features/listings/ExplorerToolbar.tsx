import { Bookmark, List, Map as MapIcon, RotateCcw, SlidersHorizontal } from 'lucide-react'
import type { ReactNode } from 'react'
import { formatCount } from '../../lib/format'
import { SORT_LABELS, type Sort } from '../../lib/searchParams'

export type View = 'list' | 'map'
type Mode = 'for_sale' | 'for_rent'

interface Props {
  total: number | null
  mode: Mode
  sort: Sort
  view: View
  filterCount: number
  onMode: (mode: Mode) => void
  onSort: (sort: Sort) => void
  onView: (view: View) => void
  onFilters: () => void
  onReset: () => void
  onSave: () => void
}

/** « N biens · Sauvegarder · Nouvelle recherche · Vente|Location · tri · Liste|Carte ». */
export function ExplorerToolbar(p: Props) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        onClick={p.onFilters}
        className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover"
      >
        <SlidersHorizontal size={15} />
        Filtres
        {p.filterCount > 0 && (
          <span className="rounded-full bg-accent-strong px-1.5 text-xs font-medium text-white">
            {p.filterCount}
          </span>
        )}
      </button>
      <span aria-live="polite" className="text-sm text-muted">
        {p.total == null ? '' : formatCount(p.total, 'bien', 'biens')}
      </span>
      <div className="ml-auto flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={p.onSave}
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 text-sm hover:bg-panel-hover"
        >
          <Bookmark size={15} />
          Sauvegarder
        </button>
        <button
          type="button"
          onClick={p.onReset}
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 text-sm hover:bg-panel-hover"
        >
          <RotateCcw size={15} />
          Nouvelle recherche
        </button>
        <Segmented label="Type de transaction">
          <SegButton active={p.mode === 'for_sale'} onClick={() => p.onMode('for_sale')}>
            Vente
          </SegButton>
          <SegButton active={p.mode === 'for_rent'} onClick={() => p.onMode('for_rent')}>
            Location
          </SegButton>
        </Segmented>
        <label className="sr-only" htmlFor="sort">
          Trier par
        </label>
        <select
          id="sort"
          value={p.sort}
          onChange={(e) => p.onSort(e.target.value as Sort)}
          className="rounded-md border border-line bg-panel px-2 py-1.5 text-sm"
        >
          {Object.entries(SORT_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <Segmented label="Affichage">
          <SegButton active={p.view === 'list'} onClick={() => p.onView('list')}>
            <List size={15} /> Liste
          </SegButton>
          <SegButton active={p.view === 'map'} onClick={() => p.onView('map')}>
            <MapIcon size={15} /> Carte
          </SegButton>
        </Segmented>
      </div>
    </div>
  )
}

function Segmented({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div
      role="group"
      aria-label={label}
      className="inline-flex rounded-md border border-line p-0.5"
    >
      {children}
    </div>
  )
}

function SegButton({
  active,
  onClick,
  children,
}: {
  active: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={`inline-flex items-center gap-1 rounded px-2.5 py-1 text-sm ${
        active ? 'bg-panel-hover text-fg' : 'text-muted hover:text-fg'
      }`}
    >
      {children}
    </button>
  )
}
