import { Search, WifiOff } from 'lucide-react'
import { lazy, Suspense, useCallback, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { ApiError } from '../../api/client'
import { parseQuery } from '../../api/listings'
import {
  fetchPlace,
  LISTINGS_ZOOM,
  useCommunes,
  useMapListings,
  type Bbox,
  type LatLng,
  type MapKind,
} from '../../api/map'
import { MapSkeleton } from '../../components/MapSkeleton'
import { useOnline } from '../../lib/useOnline'
import type { Base } from './CommuneMap'
import { CommunePanel } from './CommunePanel'
import { Legend } from './Legend'
import { BuildingPanel } from './panels/BuildingPanel'
import { pointAt, useLongPress } from './panels/pointer'
import { ZoneComparePanel } from './panels/ZoneComparePanel'

const CommuneMap = lazy(() => import('./CommuneMap'))

const KINDS: [MapKind, string][] = [
  ['for_sale', 'Vente'],
  ['for_rent', 'Location'],
]
const BASES: [Base, string][] = [
  ['plan', 'Plan'],
  ['satellite', 'Satellite'],
  ['3d', '3D'],
]

function Toggle<T extends string>(props: {
  label: string
  options: [T, string][]
  value: T
  onChange: (v: T) => void
}) {
  return (
    <div
      role="group"
      aria-label={props.label}
      className="flex rounded-lg border border-line bg-bg/95 p-0.5 text-sm shadow"
    >
      {props.options.map(([v, text]) => (
        <button
          key={v}
          type="button"
          aria-pressed={props.value === v}
          onClick={() => props.onChange(v)}
          className="rounded-md px-3 py-1 aria-pressed:bg-panel-hover aria-pressed:font-medium"
        >
          {text}
        </button>
      ))}
    </div>
  )
}

/** Filters the search bar understood, minus the town (the panel's commune replaces it). */
function linkFilters(filters: Record<string, unknown>): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [k, v] of Object.entries(filters))
    if (k !== 'city' && k !== 'kind' && v != null) out[k] = String(v)
  return out
}

function useMapSearch(setFocus: (b: Bbox) => void) {
  const [filters, setFilters] = useState<Record<string, string>>({})
  const [status, setStatus] = useState('')
  const run = async (text: string) => {
    setStatus('Recherche…')
    try {
      const parsed = await parseQuery(text)
      setFilters(linkFilters(parsed.filters))
      const city = parsed.filters.city
      if (typeof city !== 'string') {
        setStatus('Précisez une commune, par exemple « à Rennes ».')
        return
      }
      const place = await fetchPlace(city)
      setFocus(place.bbox as Bbox)
      setStatus(`Carte centrée sur ${place.name}.`)
    } catch (e) {
      setStatus(
        e instanceof ApiError && e.status === 404
          ? 'Aucune vente connue dans cette commune.'
          : 'La recherche a échoué.',
      )
    }
  }
  return { filters, status, run }
}

/**
 * The two panels the future map will host, wired here for now: « Comparer »
 * on a commune fills « Zones comparables », a right click (a long press on a
 * phone) opens the building sheet. A pinned sheet stays until unpinned;
 * an unpinned one gives way to the comparison when it sends its section
 * there (on a phone the two would overlap).
 */
function usePanels(bbox: Bbox | null) {
  const [zones, setZones] = useState<string[]>([])
  const [point, setPoint] = useState<LatLng | null>(null)
  const [pinned, setPinned] = useState(false)
  const addZone = (code: string) =>
    setZones((z) => (z.includes(code) || z.length >= 4 ? z : [...z, code]))
  const openAt = (x: number, y: number, rect: DOMRect) => {
    const at = bbox ? pointAt(bbox, rect, x, y) : null
    if (at && !(pinned && point)) setPoint(at)
  }
  const longPress = useLongPress(openAt)
  const closeSheet = () => {
    setPoint(null)
    setPinned(false)
  }
  const compareSection = (code: string) => {
    addZone(code)
    if (!pinned) closeSheet()
  }
  return {
    zones,
    setZones,
    addZone,
    compareSection,
    point,
    pinned,
    setPinned,
    openAt,
    longPress,
    closeSheet,
  }
}

/**
 * « Carte » (capture 4): sale prices by commune, ads as orange bubbles; zoomed
 * in to the street, one pin per ad instead.
 */
export function MapPage() {
  const [kind, setKind] = useState<MapKind>('for_sale')
  const [base, setBase] = useState<Base>('plan')
  const [bbox, setBbox] = useState<Bbox | null>(null)
  const [zoom, setZoom] = useState(0)
  const [focus, setFocus] = useState<Bbox | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [text, setText] = useState('')
  const communes = useCommunes(bbox, kind)
  const street = zoom >= LISTINGS_ZOOM
  const ads = useMapListings(bbox, kind, street)
  // Only at street level, and only for a box the server agreed to list: a very
  // wide screen can exceed it, and then the bubbles stay.
  const pins = street && ads.data && !ads.data.too_wide ? ads.data : undefined
  const navigate = useNavigate()
  const online = useOnline()
  // Pending covers the first box, before the map has moved, and a query paused while offline.
  const loading = communes.isPending || communes.isFetching
  const search = useMapSearch(setFocus)
  const onMove = useCallback((b: Bbox, z: number) => {
    setBbox(b)
    setZoom(z)
  }, [])
  const onOpen = useCallback(
    (id: string) => navigate(`/annonces/${encodeURIComponent(id)}`),
    [navigate],
  )
  const commune = communes.data?.communes.find((c) => c.code_commune === selected)
  const {
    zones,
    setZones,
    addZone,
    compareSection,
    point,
    pinned,
    setPinned,
    openAt,
    longPress,
    closeSheet,
  } = usePanels(bbox)

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (text.trim()) void search.run(text.trim())
  }

  return (
    <div className="relative h-full min-h-[480px]">
      <h1 className="sr-only">Carte</h1>
      <div
        className="h-full"
        onContextMenu={(e) => {
          e.preventDefault()
          openAt(e.clientX, e.clientY, e.currentTarget.getBoundingClientRect())
        }}
        {...longPress}
      >
        <Suspense fallback={<MapSkeleton />}>
          <CommuneMap
            data={communes.data}
            listings={pins}
            base={base}
            focus={focus}
            selected={selected}
            onMove={onMove}
            onSelect={setSelected}
            onOpen={onOpen}
          />
        </Suspense>
      </div>
      <div className="pointer-events-none absolute top-3 right-3 left-12 z-10 md:left-3 flex flex-wrap items-start gap-2">
        <form
          role="search"
          onSubmit={submit}
          className="pointer-events-auto flex min-w-0 flex-1 basis-80 items-center gap-2 rounded-xl border border-line bg-bg/95 px-3 py-2 shadow"
        >
          <Search size={16} aria-hidden="true" className="shrink-0 text-muted" />
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            aria-label="Décrire le bien"
            placeholder="Décrivez le bien : maison 3 chambres avec jardin à Rennes"
            className="-my-2.5 min-w-0 flex-1 bg-transparent py-2.5 text-sm outline-none placeholder:text-muted"
          />
        </form>
        <div className="pointer-events-auto flex flex-wrap gap-2">
          <Toggle label="Marché" options={KINDS} value={kind} onChange={setKind} />
          <Toggle label="Fond de carte" options={BASES} value={base} onChange={setBase} />
        </div>
        <p role="status" className="pointer-events-auto w-full text-sm empty:hidden">
          {search.status && (
            <span className="rounded-md bg-bg/95 px-2 py-1 shadow">{search.status}</span>
          )}
          {/* The prices already drawn stay; nothing new arrives until the link returns. */}
          {!online && (
            <span className="ml-2 inline-flex items-center gap-1.5 rounded-md bg-bg/95 px-2 py-1 text-muted shadow first:ml-0">
              <WifiOff size={14} aria-hidden="true" />
              Hors connexion : la carte ne se met plus à jour
            </span>
          )}
        </p>
      </div>
      <div className="absolute bottom-8 left-3 z-10 max-w-[calc(100%-4.5rem)]">
        {communes.isError ? (
          <p role="alert" className="rounded-xl border border-line bg-bg/95 p-3 text-sm shadow">
            Données de prix indisponibles.
          </p>
        ) : (
          <Legend data={communes.data} pins={pins} loading={loading} />
        )}
      </div>
      <div className="pointer-events-none absolute top-28 right-3 bottom-8 z-10 flex max-w-[calc(100%-1.5rem)] flex-col items-end gap-2 *:pointer-events-auto">
        {commune && (
          <CommunePanel
            commune={commune}
            kind={kind}
            filters={search.filters}
            onClose={() => setSelected(null)}
            onCompare={() => addZone(commune.code_commune)}
          />
        )}
        {point && (
          <BuildingPanel
            point={point}
            pinned={pinned}
            onPinnedChange={setPinned}
            onClose={closeSheet}
            onCompareSection={compareSection}
            className="min-h-0 flex-1"
          />
        )}
      </div>
      {zones.length > 0 && (
        <div className="absolute top-28 left-3 z-20 max-h-[calc(100%-9rem)] max-w-[calc(100%-1.5rem)] overflow-y-auto">
          <ZoneComparePanel codes={zones} onCodesChange={setZones} onClose={() => setZones([])} />
        </div>
      )}
    </div>
  )
}
