import type { StyleSpecification } from '@maplibre/maplibre-gl-style-spec'
import { useEffect, useRef, useState } from 'react'
import type { Commune, CommunesMap, MapListing, MapListings } from '../../api/client'
import type { Bbox } from '../../api/map'
import { MapSkeleton } from '../../components/MapSkeleton'
import { formatPrice } from '../../lib/format'
import { maplibregl } from '../../lib/maplibre'
import { readTheme } from '../../lib/theme'
import { useOnline } from '../../lib/useOnline'
import { fillColor } from './palette'

export type Base = 'plan' | 'satellite' | '3d'

// Keyless basemaps, as on the legacy map (arpent/web/static/map.js).
const PLAN = {
  dark: 'https://tiles.openfreemap.org/styles/dark',
  light: 'https://tiles.openfreemap.org/styles/liberty',
}
const SATELLITE: StyleSpecification = {
  version: 8,
  sources: {
    esri: {
      type: 'raster',
      tileSize: 256,
      attribution: 'Esri, Maxar, Earthstar Geographics',
      tiles: [
        'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      ],
    },
  },
  layers: [{ id: 'esri', type: 'raster', source: 'esri' }],
}

// When the basemap host is unreachable (ad blocker, corporate proxy), the
// style never loads and neither would our layers: fall back to a plain
// background so the prices still draw, on no map rather than not at all.
const BLANK: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: 'blank', type: 'background', paint: { 'background-color': '#202020' } }],
}

const FRANCE: Bbox = [-5.2, 41.3, 9.6, 51.1]
type Collection = maplibregl.GeoJSONSourceSpecification['data'] & object
const EMPTY = { type: 'FeatureCollection' as const, features: [] }
// Bubbles are DOM nodes (focusable, readable); past this many the DOM is the
// bottleneck, and the smallest towns are the ones that get dropped.
const MAX_BUBBLES = 150

type Props = {
  data?: CommunesMap
  /** Zoomed in to the street: the ads themselves, drawn instead of the bubbles. */
  listings?: MapListings
  base: Base
  focus: Bbox | null
  selected: string | null
  onMove: (bbox: Bbox, zoom: number) => void
  onSelect: (code: string) => void
  onOpen?: (id: string) => void
}

function styleFor(base: Base) {
  return base === 'satellite' ? SATELLITE : PLAN[readTheme() === 'light' ? 'light' : 'dark']
}

/** The commune choropleth, its outlines, the selected commune and (in 3D) the buildings. */
function addLayers(map: maplibregl.Map, base: Base) {
  if (map.getSource('communes')) return
  map.addSource('communes', { type: 'geojson', data: EMPTY })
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
  toggleBuildings(map, base === '3d')
}

/**
 * OpenFreeMap's vector source carries building heights; the satellite style
 * has no vector source, so there 3D is the tilt alone.
 */
function toggleBuildings(map: maplibregl.Map, on: boolean) {
  if (!on) {
    if (map.getLayer('buildings-3d')) map.removeLayer('buildings-3d')
    return
  }
  if (map.getSource('openmaptiles') && !map.getLayer('buildings-3d')) {
    map.addLayer({
      id: 'buildings-3d',
      type: 'fill-extrusion',
      source: 'openmaptiles',
      'source-layer': 'building',
      minzoom: 13,
      paint: {
        'fill-extrusion-color': '#9a9a9a',
        'fill-extrusion-height': ['coalesce', ['get', 'render_height'], 8],
        'fill-extrusion-base': ['coalesce', ['get', 'render_min_height'], 0],
        'fill-extrusion-opacity': 0.75,
      },
    })
  }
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

function bubble(c: Commune, onSelect: (code: string) => void): HTMLButtonElement {
  const el = document.createElement('button')
  el.type = 'button'
  // Grows with the log of the count: 1 ad and 300 ads both stay readable.
  const size = Math.round(22 + 7 * Math.log10(c.ads))
  el.style.width = el.style.height = `${size}px`
  el.className =
    'grid place-items-center rounded-full border-2 border-white bg-accent-strong text-[11px] font-semibold text-white shadow hover:bg-accent-hover'
  el.textContent = String(c.ads)
  el.setAttribute('aria-label', `${c.commune ?? c.code_commune} : ${c.ads} annonces`)
  el.addEventListener('click', (e) => {
    e.stopPropagation()
    onSelect(c.code_commune)
  })
  return el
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

function bounds(map: maplibregl.Map): Bbox {
  const b = map.getBounds()
  return [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]
}

/**
 * The Carte page's map (capture 4). Communes are drawn as the sales cells
 * they own, coloured by the commune's €/m²; orange bubbles count the active
 * ads. Loaded lazily: MapLibre is the biggest dependency of the app.
 */
export default function CommuneMap(props: Props) {
  const { data, listings, base, focus, selected, onMove, onSelect, onOpen } = props
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  const applied = useRef(base)
  const [ready, setReady] = useState(false)
  const online = useOnline()
  // Read by the map's own listeners, which are attached once.
  const latest = useRef({ data, selected, onMove, onSelect, onOpen, base })
  // Declared first, so it runs before the effects below that read it.
  useEffect(() => {
    latest.current = { data, selected, onMove, onSelect, onOpen, base }
  })

  useEffect(() => {
    if (!container.current) return
    const map = new maplibregl.Map({
      container: container.current,
      style: styleFor(latest.current.base),
      bounds: FRANCE,
      attributionControl: { compact: true },
    })
    mapRef.current = map
    // Bottom right: the top of the map belongs to the search bar and the toggles.
    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'bottom-right')
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 90 }))
    // A style (re)load drops our layers: put them back and repaint.
    const moved = () => latest.current.onMove(bounds(map), map.getZoom())
    let styled = false
    map.on('style.load', () => {
      styled = true
      setReady(true)
      const now = latest.current
      addLayers(map, now.base)
      paint(map, now.data, now.selected)
      moved()
    })
    // The skeleton comes down once a basemap, or the blank fallback below, is up.
    map.on('load', () => setReady(true))
    // Only a style that never came up: a tile failing mid-zoom also leaves
    // isStyleLoaded() false, and must not wipe a basemap that is on screen.
    let fellBack = false
    map.on('error', () => {
      if (fellBack || styled) return
      fellBack = true
      map.setStyle(BLANK, { diff: false })
    })
    map.on('moveend', moved)
    // What is actually drawn, for the end-to-end test: a layer MapLibre
    // rejected or a blocked worker leaves the map silently empty.
    map.on('idle', () => {
      if (!container.current || !map.getLayer('communes-fill')) return
      const drawn = map.queryRenderedFeatures({ layers: ['communes-fill'] }).length
      container.current.dataset.drawnCells = String(drawn)
    })
    map.on('click', 'communes-fill', (e) => {
      const code = e.features?.[0]?.properties?.code_commune
      if (typeof code === 'string') latest.current.onSelect(code)
    })
    return () => {
      map.remove()
      mapRef.current = null
    }
  }, [])

  useEffect(() => {
    const map = mapRef.current
    if (!map || applied.current === base) return
    const was = applied.current
    applied.current = base
    // Plan and 3D share a basemap: only the buildings and the tilt change.
    // A real style swap is not diffed, so `style.load` fires and our layers return.
    if ((was === 'satellite') !== (base === 'satellite'))
      map.setStyle(styleFor(base), { diff: false })
    else toggleBuildings(map, base === '3d')
    map.easeTo({ pitch: base === '3d' ? 60 : 0, duration: 600 })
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
      : bubbleCommunes(data).map((c) =>
          new maplibregl.Marker({ element: bubble(c, (code) => latest.current.onSelect(code)) })
            .setLngLat([c.lng, c.lat])
            .addTo(map),
        )
    return () => markers.forEach((m) => m.remove())
  }, [data, listings])

  useEffect(() => {
    if (focus) mapRef.current?.fitBounds(focus, { padding: 40, maxZoom: 13 })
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
      {!ready && <MapSkeleton className="absolute inset-0 z-10" offline={!online} />}
    </div>
  )
}
