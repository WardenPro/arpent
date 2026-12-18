import {
  Bookmark,
  Layers,
  List,
  Map as MapIcon,
  MapPin,
  MousePointer2,
  PanelLeftOpen,
  RotateCcw,
  Ruler,
  Scale,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { lazy, Suspense, useCallback, useContext, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { useListingCards } from '../../api/chats'
import { ApiError, type Chip, type SearchFilters } from '../../api/client'
import { useListingsPage } from '../../api/listings'
import { POIS_ZOOM, useMapPois, useSearchPins, type Bbox, type MapKind } from '../../api/map'
import { narrowScreen } from '../../lib/screen'
import {
  chipsFromFilters,
  clearFilters,
  DEFAULT_SORT,
  drawerCount,
  removeChip,
  type Sort,
} from '../../lib/searchParams'
import { useOnline } from '../../lib/useOnline'
import type { Base } from '../map/basemap'
import { MapPlaceholder } from '../map/MapPlaceholder'
import type { View } from './ExplorerToolbar'
import { FilterChips } from './FilterChips'
import { useAutoSource, useChoropleth, type ChoroplethSource } from './map/choropleth'
import { boundsOf } from './map/geo'
import { PriceRamp } from './map/PriceRamp'
import type { MapClick, MapContext, MapSlots, MapTool } from './map/slots'
import { ListingOpener } from './opener'
import { ResultsColumn } from './ResultsColumn'
import { SearchBox } from './SearchBox'

const ResultsMap = lazy(() => import('./ResultsMap'))

/** The page size of `useListingsPage`, and the API's last page. */
const PAGE_SIZE = 20
const MAX_PAGE = 500

/** Where the search is: the « 📍 Bordeaux ✕ » line under the search field. */
const PLACE_FIELDS = new Set(['city', 'zipcode', 'department', 'near'])

const BASES: [Base, string][] = [
  ['plan', 'Plan'],
  ['satellite', 'Satellite'],
  ['3d', '3D'],
]

const count = new Intl.NumberFormat('fr-FR')

/** A panel on a phone: a sheet over the bottom of the map, above the list's drawer. */
const SHEET =
  'max-md:fixed max-md:inset-x-2 max-md:top-auto max-md:bottom-[5.5rem] max-md:left-2 max-md:z-30 max-md:w-auto max-md:max-h-[55dvh]'

export interface MapExplorerProps {
  filters: SearchFilters
  page: number
  /** A new search (filters, mode, sort): back to page 1, the map view kept. */
  onFilters: (next: SearchFilters) => void
  onPage: (page: number) => void
  onView: (view: View) => void
  onSearch: (text: string) => Promise<void>
  onReset: () => void
  onSave: () => void
  onOpenFilters: () => void
  /** The places kept for the panels written alongside (see map/slots.ts). */
  slots?: MapSlots
  /**
   * Which polygons paint the €/m² (see map/choropleth.ts). Unset, the zoom
   * decides: communes, then sections once zoomed in where the data has them.
   */
  choroplethSource?: ChoroplethSource
}

const same = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i])

/**
 * The explorer's « Carte » view (the owner's mockup): the column of results
 * on the left, the map on the right with one price pin per ad of the search
 * in the zone shown, the €/m² choropleth under them, the search bar, the
 * filters and the toggles floating over it. The URL keeps the filters, the
 * page and the view; the camera, the basemap and the selection are the
 * reader's, kept while the view lives.
 */
export function MapExplorer(p: MapExplorerProps) {
  const { filters, page, slots } = p
  const navigate = useNavigate()
  const online = useOnline()
  const kind: MapKind = filters.kind === 'for_rent' ? 'for_rent' : 'for_sale'
  const [bbox, setBbox] = useState<Bbox | null>(null)
  // No WebGL2: no map, so no box will ever load and the legend has nothing to show.
  const [noMap, setNoMap] = useState(false)
  const [zoom, setZoom] = useState(0)
  const [base, setBase] = useState<Base>('plan')
  const [layers, setLayers] = useState<Layers>({ prices: true, pins: true, pois: false })
  const [tool, setTool] = useState<MapTool>('select')
  const [highlighted, setHighlighted] = useState<string | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [click, setClick] = useState<MapClick | null>(null)
  const [collapsed, setCollapsed] = useState(false)
  const [drawerOpen, setDrawerOpen] = useState(false)

  const search = useListingsPage(filters, page)
  const pins = useSearchPins(filters, bbox)
  const poisShown = layers.pois && zoom >= POIS_ZOOM
  const pois = useMapPois(bbox, poisShown)
  const autoSource = useAutoSource(p.choroplethSource ? null : bbox, zoom)
  const choropleth = useChoropleth(bbox, kind, p.choroplethSource ?? autoSource)
  const listings = search.data?.listings ?? []
  const total = search.data?.total ?? null
  const pages = total == null ? 0 : Math.min(Math.ceil(total / PAGE_SIZE), MAX_PAGE)

  // A new search (not a new page or sort): frame its ads once they arrive,
  // and forget the previous selection.
  const searchKey = JSON.stringify({ ...filters, sort: undefined })
  const [framed, setFramed] = useState<{ key: string; box: Bbox | null } | null>(null)
  if (search.data && !search.isPlaceholderData && framed?.key !== searchKey) {
    setFramed({ key: searchKey, box: boundsOf(search.data.listings) })
  }
  const [selectedFor, setSelectedFor] = useState(searchKey)
  if (selectedFor !== searchKey) {
    setSelectedFor(searchKey)
    setSelected([])
  }

  const pageIds = new Set(listings.map((l) => l.id))
  const featuredIds = selected.filter((id) => !pageIds.has(id)).slice(0, 20)
  const featured = useListingCards(featuredIds)

  const onMove = useCallback((b: Bbox, z: number) => {
    setBbox(b)
    setZoom(z)
  }, [])
  const onSelect = useCallback((ids: string[]) => {
    setSelected((prev) => (same(prev, ids) ? prev : ids))
    // On a phone the rows are in the drawer: pull it up to show the ad.
    if (ids.length && narrowScreen()) setDrawerOpen(true)
  }, [])
  // In the split view the ad opens in the panel, beside the conversation.
  const opener = useContext(ListingOpener)
  const onOpen = useCallback(
    (id: string) => (opener ? opener(id) : navigate(`/annonces/${encodeURIComponent(id)}`)),
    [navigate, opener],
  )
  const onMapClick = useCallback(
    (at: MapClick) => {
      setClick(at)
      slots?.onMapClick?.(at)
    },
    [slots],
  )
  const onMapInspect = useCallback((at: MapClick) => slots?.onMapInspect?.(at), [slots])

  const chips = chipsFromFilters(filters)
  const placeChips = chips.filter((c) => PLACE_FIELDS.has(c.field))
  const otherChips = chips.filter((c) => !PLACE_FIELDS.has(c.field))
  const remove = (c: Chip) => p.onFilters(removeChip(filters, c))
  const context: MapContext = { bbox, zoom, kind, click, selected }
  const pinData = pins.data
  const error = search.isError
    ? search.error instanceof ApiError && search.error.status === 503
      ? 'Données indisponibles'
      : 'La recherche a échoué'
    : null

  return (
    <div className="relative flex h-full min-h-[480px] w-full overflow-hidden">
      <ResultsColumn
        total={total}
        page={page}
        pages={pages}
        listings={listings}
        loading={search.isPending}
        busy={search.isFetching}
        error={error}
        onRetry={() => void search.refetch()}
        onClearFilters={() => p.onFilters(clearFilters(filters))}
        sort={filters.sort ?? DEFAULT_SORT}
        onSort={(sort: Sort) => p.onFilters({ ...filters, sort })}
        onPage={p.onPage}
        highlighted={highlighted}
        selected={selected}
        onHover={setHighlighted}
        featured={featured.data ?? []}
        onClearSelection={() => setSelected([])}
        collapsed={collapsed}
        onCollapse={() => setCollapsed(true)}
        drawerOpen={drawerOpen}
        onDrawer={setDrawerOpen}
        schoolLevel={filters.school_level}
      />
      <div className="relative min-w-0 flex-1">
        <Suspense fallback={<MapPlaceholder offline={!online} />}>
          <ResultsMap
            pins={pinData?.listings ?? []}
            choropleth={choropleth.data}
            layers={layers}
            pois={poisShown ? (pois.data?.places ?? []) : []}
            base={base}
            highlighted={highlighted}
            selected={selected}
            frame={framed?.box ?? null}
            tool={tool}
            onMove={onMove}
            onSelect={onSelect}
            onOpen={onOpen}
            onMapClick={onMapClick}
            onMapInspect={onMapInspect}
            onUnavailable={() => setNoMap(true)}
            compared={slots?.compared}
          />
        </Suspense>

        {collapsed && (
          <button
            type="button"
            onClick={() => setCollapsed(false)}
            aria-label={`Déplier la liste${total != null ? ` (${count.format(total)} biens)` : ''}`}
            title="Déplier la liste"
            className="absolute top-1/2 left-0 z-10 hidden -translate-y-1/2 items-center gap-1 rounded-r-xl border border-l-0 border-line bg-bg px-2 py-3 text-sm shadow-lg hover:bg-panel-hover md:flex"
          >
            <PanelLeftOpen size={16} />
          </button>
        )}

        {/* Top left, under MapLibre's zoom, compass and location buttons, and
            over the floating bars a narrow map wraps down to it (the tools
            stay clear on the right); on a phone, a sheet over the bottom. */}
        {slots?.comparables && (
          <div
            className={`pointer-events-auto absolute top-[9.5rem] left-3 z-20 max-h-[calc(100%-13rem)] max-w-[calc(100%-1.5rem)] overflow-y-auto ${SHEET}`}
          >
            {slots.comparables(context)}
          </div>
        )}

        <div className="pointer-events-none absolute top-3 right-3 left-14 z-10 flex flex-wrap items-start gap-2 max-md:left-12">
          <div className="pointer-events-auto flex min-w-0 flex-1 basis-80 flex-col gap-2 md:max-w-xl">
            <SearchBox
              variant="floating"
              onSearch={p.onSearch}
              placeholder="Maison plein pied près de Bordeaux"
              footer={
                placeChips.length > 0 && (
                  <ul
                    aria-label="Lieu de la recherche"
                    className="flex flex-wrap gap-x-3 gap-y-1 border-t border-line px-3 py-1.5 text-sm"
                  >
                    {placeChips.map((c) => (
                      <li key={c.field} className="inline-flex items-center gap-1">
                        <MapPin size={14} aria-hidden="true" className="text-accent-fg" />
                        {c.label}
                        <button
                          type="button"
                          onClick={() => remove(c)}
                          aria-label={`Retirer ${c.label}`}
                          className="rounded-full p-0.5 text-muted hover:bg-panel-hover hover:text-fg"
                        >
                          <X size={13} />
                        </button>
                      </li>
                    ))}
                  </ul>
                )
              }
            />
            {chips.length > 0 && (
              <FilterChips
                floating
                alwaysClear
                chips={otherChips}
                onRemove={remove}
                onClear={() => p.onFilters(clearFilters(filters))}
              />
            )}
          </div>

          <div className="pointer-events-auto ml-auto flex flex-col items-end gap-2">
            <div className="flex flex-wrap items-center justify-end gap-1.5">
              <Floating onClick={p.onSave} label="Sauvegarder" icon={<Bookmark size={15} />} />
              <Floating
                onClick={p.onReset}
                label="Nouvelle recherche"
                icon={<RotateCcw size={15} />}
              />
              {total != null && (
                <span
                  title="Biens de la recherche"
                  className="rounded-lg border-2 border-accent-strong bg-bg px-2 py-1 text-sm font-semibold text-accent-fg tabular-nums shadow"
                >
                  {count.format(total)}
                  <span className="sr-only"> biens</span>
                </span>
              )}
              <button
                type="button"
                onClick={p.onOpenFilters}
                className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-bg px-3 py-1.5 text-sm shadow hover:bg-panel-hover"
              >
                <SlidersHorizontal size={15} />
                Filtres{drawerCount(filters) > 0 && ` (${drawerCount(filters)})`}
              </button>
            </div>
            <div className="flex flex-wrap justify-end gap-1.5">
              <Toggle label="Type de transaction">
                <ToggleButton
                  active={kind === 'for_sale'}
                  onClick={() => p.onFilters({ ...filters, kind: 'for_sale' })}
                >
                  Vente
                </ToggleButton>
                <ToggleButton
                  active={kind === 'for_rent'}
                  onClick={() => p.onFilters({ ...filters, kind: 'for_rent' })}
                >
                  Location
                </ToggleButton>
              </Toggle>
              <Toggle label="Affichage">
                <ToggleButton active={false} onClick={() => p.onView('list')}>
                  <List size={15} /> Liste
                </ToggleButton>
                <ToggleButton active onClick={() => p.onView('map')}>
                  <MapIcon size={15} /> Carte
                </ToggleButton>
              </Toggle>
            </div>
            <div className="flex gap-1.5">
              <Toggle label="Outils de la carte">
                <ToggleButton
                  active={tool === 'select'}
                  onClick={() => setTool('select')}
                  title="Sélection"
                >
                  <MousePointer2 size={15} aria-hidden="true" />
                  <span className="sr-only">Sélection</span>
                </ToggleButton>
                <ToggleButton
                  active={tool === 'measure'}
                  onClick={() => setTool(tool === 'measure' ? 'select' : 'measure')}
                  title="Règle : mesurer une distance"
                >
                  <Ruler size={15} aria-hidden="true" />
                  <span className="sr-only">Règle</span>
                </ToggleButton>
                {slots?.comparedCount !== undefined && (
                  <button
                    type="button"
                    onClick={slots.onCompare}
                    disabled={slots.comparedCount === 0}
                    aria-label={`${slots.comparedCount} ${slots.comparedCount > 1 ? 'zones comparées' : 'zone comparée'}`}
                    title={
                      slots.comparedCount === 0
                        ? 'Cliquez sur une zone de la carte, puis « Comparer »'
                        : 'Zones comparées : afficher ou replier'
                    }
                    className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-sm text-muted hover:text-fg disabled:cursor-default disabled:opacity-60 disabled:hover:text-muted"
                  >
                    <Scale size={15} aria-hidden="true" />
                    <span className="font-semibold tabular-nums">{slots.comparedCount}</span>
                  </button>
                )}
              </Toggle>
              <LayersMenu
                layers={layers}
                onChange={setLayers}
                poisNote={
                  !layers.pois
                    ? null
                    : zoom < POIS_ZOOM
                      ? 'Zoomez sur une ville pour les voir'
                      : pois.data?.available === false
                        ? 'Référentiel pas encore construit'
                        : null
                }
              />
            </div>
            {slots?.building && (
              <div className={`max-h-[calc(100vh-14rem)] w-80 max-w-full overflow-y-auto ${SHEET}`}>
                {slots.building(context)}
              </div>
            )}
          </div>
        </div>

        <div className="pointer-events-none absolute inset-x-3 bottom-8 z-10 flex flex-col items-start gap-2 max-md:bottom-[5rem] md:flex-row md:items-end md:justify-between">
          {!noMap && (
            <div className="pointer-events-auto flex max-w-full flex-col gap-1.5">
              <PriceRamp
                data={choropleth.data}
                loading={choropleth.loading}
                error={choropleth.error}
              />
              <PinsNote data={pinData} />
            </div>
          )}
          <div
            role="group"
            aria-label="Fond de carte"
            className="pointer-events-auto flex rounded-lg border border-line bg-bg/95 p-0.5 text-sm shadow max-md:order-first"
          >
            {BASES.map(([v, text]) => (
              <button
                key={v}
                type="button"
                aria-pressed={base === v}
                onClick={() => setBase(v)}
                className="rounded-md px-3 py-1 aria-pressed:bg-accent/15 aria-pressed:font-medium aria-pressed:text-accent-fg"
              >
                {text}
              </button>
            ))}
            {/* No sunlight layer yet: said, not invented. */}
            <button
              type="button"
              aria-disabled="true"
              title="Bientôt disponible"
              className="cursor-not-allowed rounded-md px-3 py-1 text-muted/70 max-md:hidden"
            >
              Ensoleillement
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

/** Under the legend: what the pins stand for when not every ad could be pinned. */
function PinsNote({
  data,
}: {
  data?: { total: number; listings: unknown[]; truncated: boolean; too_wide: boolean }
}) {
  if (!data || (!data.truncated && !data.too_wide)) return null
  return (
    <p
      role="status"
      className="w-72 max-w-full rounded-lg bg-bg/95 px-3 py-1.5 text-xs text-muted shadow"
    >
      {data.too_wide
        ? 'Zoomez pour épingler les annonces.'
        : `Les ${count.format(data.listings.length)} annonces les plus récentes sur ${count.format(data.total)} sont épinglées : zoomez pour voir les autres.`}
    </p>
  )
}

function Floating({
  onClick,
  label,
  icon,
}: {
  onClick: () => void
  label: string
  icon: ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-bg px-3 py-1.5 text-sm shadow hover:bg-panel-hover"
    >
      {icon}
      <span className="max-md:sr-only">{label}</span>
    </button>
  )
}

function Toggle({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div
      role="group"
      aria-label={label}
      className="inline-flex rounded-lg border border-line bg-bg p-0.5 shadow"
    >
      {children}
    </div>
  )
}

function ToggleButton({
  active,
  onClick,
  title,
  children,
}: {
  active: boolean
  onClick: () => void
  title?: string
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      title={title}
      className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-sm ${
        active ? 'bg-accent/15 font-medium text-accent-fg' : 'text-muted hover:text-fg'
      }`}
    >
      {children}
    </button>
  )
}

type Layers = { prices: boolean; pins: boolean; pois: boolean }

/** « Calques »: the €/m² choropleth, the pins, and the stations and schools, each on or off. */
function LayersMenu({
  layers,
  onChange,
  poisNote,
}: {
  layers: Layers
  onChange: (next: Layers) => void
  /** Why the stations and schools are not on the map yet, if they are not. */
  poisNote: string | null
}) {
  const [open, setOpen] = useState(false)
  return (
    <div className="relative">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        aria-controls="map-layers"
        className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-bg px-2.5 py-1.5 text-sm shadow hover:bg-panel-hover"
      >
        <Layers size={15} aria-hidden="true" />
        Calques
      </button>
      {open && (
        <fieldset
          id="map-layers"
          className="absolute top-full right-0 z-20 mt-1 w-56 space-y-1 rounded-lg border border-line bg-bg p-2 text-sm shadow-lg"
        >
          <legend className="sr-only">Calques affichés</legend>
          <label className="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-panel-hover">
            <input
              type="checkbox"
              checked={layers.prices}
              onChange={(e) => onChange({ ...layers, prices: e.target.checked })}
            />
            Prix au m²
          </label>
          <label className="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-panel-hover">
            <input
              type="checkbox"
              checked={layers.pins}
              onChange={(e) => onChange({ ...layers, pins: e.target.checked })}
            />
            Annonces
          </label>
          <label className="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-panel-hover">
            <input
              type="checkbox"
              checked={layers.pois}
              onChange={(e) => onChange({ ...layers, pois: e.target.checked })}
            />
            Gares et écoles
          </label>
          <p className="px-1 text-xs text-muted">
            {poisNote ?? 'Gares SNCF (ni métro ni tram), écoles, collèges et lycées.'}
          </p>
        </fieldset>
      )}
    </div>
  )
}
