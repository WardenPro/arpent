import { useEffect, useRef, useState } from 'react'
import type { Commune, CommunesMap, Department, MapListing, MapListings } from '../../api/client'
import type { Bbox } from '../../api/map'
import { formatPrice } from '../../lib/format'
import { bounds, maplibregl, startMap, watchBasemap } from '../../lib/maplibre'
import { useOnline } from '../../lib/useOnline'
import { FRANCE, styleFor, switchBase, toggleBuildings, type Base } from './basemap'
import { MapPlaceholder } from './MapPlaceholder'
import { fillColor } from './palette'
import { rentText } from './rents'
import { communeZoom } from './zoom'

export type { Base } from './basemap'

type Collection = maplibregl.GeoJSONSourceSpecification['data'] & object
const EMPTY = { type: 'FeatureCollection' as const, features: [] }
// Bubbles are DOM nodes (focusable, readable); past this many the DOM is the
// bottleneck, and the smallest towns are the ones that get dropped.
const MAX_BUBBLES = 150
/**
 * The flight to the town searched, however far: the time ResultsMap takes too.
 * Its prices and ads are asked only on landing (`moveend`), and MapLibre's own
 * pace takes 3.6 s from France on a phone, 6 s from Nancy to La Ciotat.
 */
const FLIGHT_MS = 800

type Props = {
  data?: CommunesMap
  /** Zoomed in to the street: the ads themselves, drawn instead of the bubbles. */
  listings?: MapListings
  base: Base
  focus: Bbox | null
  selected: string | null
  /** `live` while a hand still drags the map, its glide included; else where it came to rest. */
  onMove: (bbox: Bbox, zoom: number, live: boolean) => void
  onSelect: (code: string) => void
  onOpen?: (id: string) => void
  /** MapLibre could not start (no WebGL2): the page drops what only a map can fill. */
  onUnavailable?: () => void
}

/** The outlines of the overview (arpent/departements.py): Licence Ouverte, credited. */
const OUTLINES_CREDIT = 'Départements © IGN, Etalab'

/**
 * The commune choropleth, its outlines, the selected commune, the outlines
 * of the overview's départements and (in 3D) the buildings.
 */
function addLayers(map: maplibregl.Map, base: Base) {
  if (map.getSource('communes')) return
  map.addSource('communes', { type: 'geojson', data: EMPTY, attribution: OUTLINES_CREDIT })
  map.addLayer({
    id: 'communes-fill',
    type: 'fill',
    source: 'communes',
    paint: { 'fill-color': fillColor([]), 'fill-opacity': 0.62 },
  })
  map.addLayer({
    id: 'communes-selected',
    type: 'line',
    source: 'communes',
    filter: ['==', ['get', 'code_commune'], ''],
    paint: { 'line-color': '#ffffff', 'line-width': 1.5 },
  })
  // Only the overview's features carry a département: the commune cells stay unlined.
  map.addLayer({
    id: 'departements-outline',
    type: 'line',
    source: 'communes',
    filter: ['has', 'departement'],
    paint: { 'line-color': '#ffffff', 'line-width': 1, 'line-opacity': 0.8 },
  })
  toggleBuildings(map, base === '3d')
}

/**
 * Writes the data into our source, if our layers are there. Not gated on
 * `map.isStyleLoaded()`: that stays false while any tile of any source is
 * loading — through every zoom — and the box's new communes were then never
 * drawn. A style swap is the one moment our source is missing; `style.load`
 * repaints with the latest data once the new style is up.
 */
function paint(map: maplibregl.Map, data: CommunesMap | undefined, selected: string | null) {
  const source = map.getSource('communes') as maplibregl.GeoJSONSource | undefined
  if (!source) return
  source.setData((data as unknown as Collection | undefined) ?? EMPTY)
  map.setPaintProperty('communes-fill', 'fill-color', fillColor(data?.breaks ?? []))
  map.setFilter('communes-selected', ['==', ['get', 'code_commune'], selected ?? ''])
}

/** An orange bubble counting `ads`; `label` is what it says to a screen reader. */
function bubble(ads: number, label: string, onClick: () => void): HTMLButtonElement {
  const el = document.createElement('button')
  el.type = 'button'
  // Grows with the log of the count: 1 ad and 300 ads both stay readable.
  const size = Math.round(22 + 7 * Math.log10(ads))
  el.style.width = el.style.height = `${size}px`
  el.className =
    'grid place-items-center rounded-full border-2 border-white bg-accent-strong text-[11px] font-semibold text-white shadow hover:bg-accent-hover'
  el.textContent = String(ads)
  el.setAttribute('aria-label', label)
  el.addEventListener('click', (e) => {
    e.stopPropagation()
    onClick()
  })
  return el
}

/** What pointing at a place says of its rents, where the national estimates colour the map. */
function rentsAt(data: CommunesMap | undefined, props?: Record<string, unknown>): string {
  if (!data?.reference || !props) return ''
  const commune = data.communes.find((c) => c.code_commune === props.code_commune)
  if (commune) return rentText(commune.commune ?? commune.code_commune, commune)
  const department = data.departments.find((d) => d.code === props.departement)
  return department ? rentText(department.nom, department) : ''
}

function communeBubble(
  c: Commune,
  data: CommunesMap,
  onSelect: (code: string) => void,
): HTMLButtonElement {
  const el = bubble(c.ads, `${c.commune ?? c.code_commune} : ${c.ads} annonces`, () =>
    onSelect(c.code_commune),
  )
  el.title = rentsAt(data, { code_commune: c.code_commune })
  return el
}

/** The count inside a département of the overview: a click zooms in on it. */
function departmentBubble(d: Department, data: CommunesMap, onZoom: () => void): HTMLButtonElement {
  const el = bubble(d.ads, `${d.nom} (${d.code}) : ${d.ads} annonces, zoomer dessus`, onZoom)
  const rents = rentsAt(data, { departement: d.code })
  el.title = `${rents || d.nom} : cliquer pour zoomer`
  return el
}

/** The least zoom where this map shows communes rather than the overview. */
function leastCommuneZoom(map: maplibregl.Map, lat: number): number {
  const c = map.getContainer()
  return communeZoom(c.clientWidth, c.clientHeight, lat)
}

/**
 * Into a département of the overview: the whole of it when it fits the
 * communes' view, else as much as that view allows, on its middle.
 */
function flyInto(map: maplibregl.Map, d: Department) {
  const least = leastCommuneZoom(map, d.lat)
  const fit = map.cameraForBounds(d.bbox as Bbox, { padding: 40 })
  map.flyTo({ center: fit?.center ?? [d.lng, d.lat], zoom: Math.max(fit?.zoom ?? least, least) })
}

/** One ad at street level: its price, a real link to its page. */
function pin(l: MapListing, onOpen: (id: string) => void): HTMLAnchorElement {
  const el = document.createElement('a')
  el.href = `/annonces/${encodeURIComponent(l.id)}`
  el.className =
    'rounded-full border border-white bg-accent-strong px-2 py-0.5 text-xs font-semibold whitespace-nowrap text-white shadow hover:bg-accent-hover'
  el.textContent = formatPrice(l.price, l.kind)
  el.setAttribute('aria-label', `${l.title ?? 'Annonce'} — ${el.textContent}`)
  el.addEventListener('click', (e) => {
    e.stopPropagation()
    // A modified click (new tab, new window) is left to the browser.
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button !== 0) return
    e.preventDefault()
    onOpen(l.id)
  })
  return el
}

function bubbleCommunes(data?: CommunesMap): Commune[] {
  return (data?.communes ?? [])
    .filter((c) => c.ads > 0)
    .sort((a, b) => b.ads - a.ads)
    .slice(0, MAX_BUBBLES)
}

/**
 * The Carte page's map (capture 4). Communes are drawn as the sales cells
 * they own, coloured by the commune's €/m²; orange bubbles count the active
 * ads. Wider than a region, the overview: the départements outlined, each
 * coloured by its €/m² and counting its ads inside, a click away from their
 * communes. Loaded lazily: MapLibre is the biggest dependency of the app.
 */
export default function CommuneMap(props: Props) {
  const { data, listings, base, focus, selected, onMove, onSelect, onOpen, onUnavailable } = props
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  const applied = useRef(base)
  const [ready, setReady] = useState(false)
  const [unavailable, setUnavailable] = useState(false)
  const online = useOnline()
  // Read by the map's own listeners, which are attached once.
  // Stryker disable next-line ObjectLiteral: the effect just below fills it before any effect reads it
  const latest = useRef({ data, selected, onMove, onSelect, onOpen, onUnavailable, base })
  // Declared first, so it runs before the effects below that read it.
  useEffect(() => {
    latest.current = { data, selected, onMove, onSelect, onOpen, onUnavailable, base }
  })

  useEffect(() => {
    if (!container.current) return
    const map = startMap({
      container: container.current,
      style: styleFor(latest.current.base),
      bounds: FRANCE,
      attributionControl: { compact: true },
    })
    if (!map) {
      setUnavailable(true)
      latest.current.onUnavailable?.()
      return
    }
    mapRef.current = map
    // Bottom right: the top of the map belongs to the search bar and the toggles.
    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'bottom-right')
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 90 }))
    const moved = (live: boolean) => latest.current.onMove(bounds(map), map.getZoom(), live)
    const stopWaiting = watchBasemap(map, {
      ready: () => setReady(true),
      repaint: () => {
        const now = latest.current
        addLayers(map, now.base)
        paint(map, now.data, now.selected)
        moved(false)
      },
    })
    // A drag (mouse or finger) and the glide after it: the box follows the
    // hand, not only where it lets go. A zoom of the wheel or the buttons, a
    // flight, ends within a moment: its box is asked once, where it ends.
    let dragging = false
    map.on('dragstart', () => {
      dragging = true
    })
    map.on('move', () => {
      if (dragging) moved(true)
    })
    map.on('moveend', () => {
      dragging = false
      moved(false)
    })
    // What is actually drawn, for the end-to-end test: a layer MapLibre
    // rejected or a blocked worker leaves the map silently empty.
    map.on('idle', () => {
      if (!container.current || !map.getLayer('communes-fill')) return
      const drawn = map.queryRenderedFeatures({ layers: ['communes-fill'] }).length
      container.current.dataset.drawnCells = String(drawn)
    })
    map.on('click', 'communes-fill', (e) => {
      const props = e.features?.[0]?.properties
      if (typeof props?.code_commune === 'string') latest.current.onSelect(props.code_commune)
      // A département of the overview: down to its communes.
      const d = latest.current.data?.departments.find((d) => d.code === props?.departement)
      if (d) flyInto(map, d)
    })
    // Most places have an estimate and no ad, so no bubble to name them.
    map.on('mousemove', 'communes-fill', (e) => {
      map.getCanvas().title = rentsAt(latest.current.data, e.features?.[0]?.properties)
    })
    map.on('mouseleave', 'communes-fill', () => {
      map.getCanvas().title = ''
    })
    return () => {
      stopWaiting()
      map.remove()
      mapRef.current = null
    }
  }, [])

  useEffect(() => {
    const map = mapRef.current
    if (!map || applied.current === base) return
    const was = applied.current
    applied.current = base
    switchBase(map, was, base)
  }, [base])

  useEffect(() => {
    const map = mapRef.current
    if (map) paint(map, data, selected)
  }, [data, selected])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    // At street level the ads replace their commune's bubble, which would cover them.
    const markers = listings
      ? listings.listings.map((l) =>
          new maplibregl.Marker({ element: pin(l, (id) => latest.current.onOpen?.(id)) })
            .setLngLat([l.lng, l.lat])
            .addTo(map),
        )
      : data?.too_wide
        ? data.departments
            .filter((d) => d.ads > 0)
            .map((d) =>
              new maplibregl.Marker({ element: departmentBubble(d, data, () => flyInto(map, d)) })
                .setLngLat([d.lng, d.lat])
                .addTo(map),
            )
        : bubbleCommunes(data).map((c) =>
            new maplibregl.Marker({
              element: communeBubble(c, data!, (code) => latest.current.onSelect(code)),
            })
              .setLngLat([c.lng, c.lat])
              .addTo(map),
          )
    return () => markers.forEach((m) => m.remove())
  }, [data, listings])

  useEffect(() => {
    if (focus) mapRef.current?.fitBounds(focus, { padding: 40, maxZoom: 13, duration: FLIGHT_MS })
  }, [focus])

  return (
    <div className="relative h-full w-full">
      <div
        ref={container}
        data-testid="commune-map"
        role="region"
        aria-label="Carte des prix par commune"
        className="h-full w-full"
      />
      {/* A sibling, not a child: MapLibre owns what is drawn inside the container. */}
      <MapPlaceholder offline={!online} leaving={ready} unavailable={unavailable} />
    </div>
  )
}
