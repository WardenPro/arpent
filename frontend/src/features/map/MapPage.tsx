import { Search, WifiOff } from 'lucide-react'
import { Suspense, useCallback, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { ApiError, type Commune } from '../../api/client'
import { parseQuery } from '../../api/listings'
import {
  fetchPlace,
  LISTINGS_ZOOM,
  useCommunes,
  useMapListings,
  type Bbox,
  type MapKind,
} from '../../api/map'
import { fromChoice, FURNISHED_CHOICES, toChoice, type FurnishedChoice } from '../../lib/furnished'
import { useOnline } from '../../lib/useOnline'
import { BASES, type Base } from './basemap'
import { CommunePanel } from './CommunePanel'
import { Legend } from './Legend'
import { lazyMap } from './lazyMap'
import { useLiveMove, type View } from './liveMove'
import { MapNotLoaded, MapPlaceholder } from './MapPlaceholder'

const CommuneMap = lazyMap(() => import('./CommuneMap'), MapNotLoaded)

const KINDS: [MapKind, string][] = [
  ['for_sale', 'Vente'],
  ['for_rent', 'Location'],
]

// Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
const NO_CLASS = ''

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

/**
 * Filters the search bar understood, minus the town (the panel's commune
 * replaces it) and the furnished state (the page's own toggle).
 */
function linkFilters(filters: Record<string, unknown>): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [k, v] of Object.entries(filters))
    if (k !== 'city' && k !== 'kind' && k !== 'furnished' && v != null) out[k] = String(v)
  return out
}

function useMapSearch(
  setFocus: (b: Bbox) => void,
  /** « T2 meublé à Nancy »: the rents of the furnished homes. */
  onRental: (furnished: boolean) => void,
) {
  const [filters, setFilters] = useState<Record<string, string>>({})
  const [status, setStatus] = useState('')
  const run = async (text: string) => {
    setStatus('Recherche…')
    try {
      const parsed = await parseQuery(text)
      setFilters(linkFilters(parsed.filters))
      const { city, furnished } = parsed.filters
      if (parsed.filters.kind === 'for_rent' && typeof furnished === 'boolean') onRental(furnished)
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
          ? 'Commune introuvable dans les ventes et annonces disponibles.'
          : 'La recherche a échoué.',
      )
    }
  }
  return { filters, status, run }
}

/**
 * « Carte » (capture 4): sale prices by commune, ads as orange bubbles; zoomed
 * in to the street, one pin per ad instead. Zoomed out past a region (the
 * page opens on France), the overview: the départements outlined, coloured
 * by price, their ads counted inside.
 */
export function MapPage() {
  const [kind, setKind] = useState<MapKind>('for_sale')
  // The rentals counted: all of them when unset. A sale has no such side.
  const [furnished, setFurnished] = useState<boolean>()
  const [base, setBase] = useState<Base>('plan')
  const [view, setView] = useState<View | null>(null)
  const bbox = view?.bbox ?? null
  const zoom = view?.zoom ?? 0
  const [focus, setFocus] = useState<Bbox | null>(null)
  const [selected, setSelected] = useState<Commune | null>(null)
  const [text, setText] = useState('')
  // No WebGL2, or the map's code missing: no map, so no box will ever load and the legend has nothing to show.
  const [noMap, setNoMap] = useState(false)
  const communes = useCommunes(bbox, kind, furnished)
  const street = zoom >= LISTINGS_ZOOM
  const ads = useMapListings(bbox, kind, street, furnished)
  // Only at street level, and only for a box the server agreed to list: a very
  // wide screen can exceed it, and then the bubbles stay.
  const pins = street && ads.data && !ads.data.too_wide ? ads.data : undefined
  const navigate = useNavigate()
  const online = useOnline()
  // Pending covers the first box, before the map has moved, and a query paused while offline.
  const loading = communes.isPending || communes.isFetching
  const search = useMapSearch(setFocus, (state) => {
    setKind('for_rent')
    setFurnished(state)
  })
  // Dragged, the map asks for its next box only once the last one has loaded.
  const onMove = useLiveMove(setView, communes.isFetching || ads.isFetching)
  const onOpen = useCallback(
    (id: string) => navigate(`/annonces/${encodeURIComponent(id)}`),
    [navigate],
  )
  const listed = communes.data?.communes.find((c) => c.code_commune === selected?.code_commune)
  // Keep the selected town on a market change, even if it has no active rentals.
  const inside =
    selected &&
    bbox &&
    selected.lng >= bbox[0] &&
    selected.lng <= bbox[2] &&
    selected.lat >= bbox[1] &&
    selected.lat <= bbox[3]
  const commune =
    listed ??
    (inside && selected && communes.data && !communes.data.too_wide
      ? {
          ...selected,
          sales: 0,
          rents: 0,
          ads: 0,
          median_ppsqm: null,
          by_furnishing: null,
          reference_ppsqm: null,
        }
      : undefined)

  const changeKind = (next: MapKind) => {
    setKind(next)
    if (next !== 'for_rent') setFurnished(undefined)
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (text.trim()) void search.run(text.trim())
  }

  const legendBox = `absolute bottom-8 left-3 z-10 max-w-[calc(100%-4.5rem)] md:left-6 ${commune ? 'hidden @3xl/workspace:block' : NO_CLASS}`
  return (
    <div className="relative flex h-full min-h-[480px] flex-col gap-3">
      <h1 className="sr-only">Carte</h1>
      <div className="absolute inset-0">
        <Suspense fallback={<MapPlaceholder offline={!online} />}>
          <CommuneMap
            data={communes.data}
            listings={pins}
            base={base}
            focus={focus}
            selected={selected?.code_commune ?? null}
            onMove={onMove}
            onSelect={(code) =>
              setSelected(communes.data?.communes.find((c) => c.code_commune === code) ?? null)
            }
            onOpen={onOpen}
            onUnavailable={() => setNoMap(true)}
          />
        </Suspense>
      </div>
      <div className="pointer-events-none relative z-10 mt-3 mr-3 ml-12 flex shrink-0 flex-wrap items-center gap-2 md:mx-6 md:mt-6">
        <form
          role="search"
          onSubmit={submit}
          className="pointer-events-auto flex min-w-0 flex-1 basis-80 items-center gap-2 rounded-2xl border border-line bg-panel px-4 py-3 shadow-lg md:py-4"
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
        <div className="pointer-events-auto flex flex-wrap gap-2 md:rounded-2xl md:border md:border-line md:bg-panel md:p-2">
          <Toggle label="Marché" options={KINDS} value={kind} onChange={changeKind} />
          {kind === 'for_rent' && (
            <Toggle<FurnishedChoice>
              label="Meublé ou non"
              options={FURNISHED_CHOICES}
              value={toChoice(furnished)}
              onChange={(choice) => setFurnished(fromChoice(choice))}
            />
          )}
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
      {!noMap && (
        <div className={legendBox}>
          {communes.isError ? (
            <p role="alert" className="rounded-xl border border-line bg-bg/95 p-3 text-sm shadow">
              Données de prix indisponibles.
            </p>
          ) : (
            <Legend kind={kind} data={communes.data} pins={pins} loading={loading} />
          )}
        </div>
      )}
      {commune && (
        <div className="relative z-10 mr-3 mb-8 max-w-[calc(100%-1.5rem)] self-end overflow-y-auto md:mr-6">
          <CommunePanel
            commune={commune}
            kind={kind}
            filters={search.filters}
            furnished={furnished}
            reference={communes.data!.reference}
            // Over all rentals, the caveat counts those of the whole zone: the legend's.
            caveats={furnished === undefined ? undefined : communes.data!.caveats}
            onClose={() => setSelected(null)}
          />
        </div>
      )}
    </div>
  )
}
