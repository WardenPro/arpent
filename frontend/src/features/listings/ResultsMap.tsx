import type { Feature, FeatureCollection } from 'geojson'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { MapListing, MapPoi } from '../../api/client'
import type { Bbox } from '../../api/map'
import { MapOfflineNotice } from '../../components/MapOfflineNotice'
import { formatDistance, formatPrice, pinLabel, poiLabel } from '../../lib/format'
import { maplibregl, startMap } from '../../lib/maplibre'
import { reducedMotion } from '../../lib/screen'
import { useOnline } from '../../lib/useOnline'
import { blank, FRANCE, styleFor, switchBase, toggleBuildings, type Base } from '../map/basemap'
import { MapPlaceholder, TILES_PATIENCE_MS } from '../map/MapPlaceholder'
import { fillColor } from '../map/palette'
import { sectionFill } from '../map/sections'
import type { Choropleth } from './map/choropleth'
import { clusterPoints } from './map/cluster'
import { pathLength, type LngLat } from './map/measure'
import type { MapClick, MapTool, MapZone } from './map/slots'

const EMPTY: FeatureCollection = { type: 'FeatureCollection', features: [] }
/** How far in a group may zoom: past it, a group is ads at one address. */
const MAX_ZOOM = 18
/** Pins this far off screen are still laid out, so a pan does not pop them in. */
const MARGIN_PX = 80
/** The flight from France to the first box framed, once the map has drawn. */
const FIRST_FRAME_MS = 800
const RULER = '#c94a18'
/** A finger held this long without moving opens what a right click opens. */
const LONG_PRESS_MS = 550
const LONG_PRESS_SLOP_PX = 10

// The controls speak French, as the rest of the page.
const LOCALE = {
  'NavigationControl.ZoomIn': 'Zoomer',
  'NavigationControl.ZoomOut': 'Dézoomer',
  'NavigationControl.ResetBearing': 'Boussole : remettre le nord en haut',
  'GeolocateControl.FindMyLocation': 'Me localiser',
  'GeolocateControl.LocationNotAvailable': 'Position indisponible',
}

export interface ResultsMapProps {
  /** Every ad of the search inside the box (the server's pins), newest first. */
  pins: MapListing[]
  choropleth?: Choropleth
  layers: { prices: boolean; pins: boolean; pois?: boolean }
  /** The stations and schools of the box (« Gares et écoles »), drawn when `layers.pois`. */
  pois?: MapPoi[]
  base: Base
  /** Hovered in the list: its pin (or its group) stands out. */
  highlighted: string | null
  /** Picked on the map: a pin, or a group too tight to split. */
  selected: string[]
  /**
   * A new box to frame: a new search, a place. The reader's zoom is kept
   * otherwise. The first waits for the map's first draw, then is flown to.
   */
  frame: Bbox | null
  tool: MapTool
  onMove: (bbox: Bbox, zoom: number) => void
  onSelect: (ids: string[]) => void
  onOpen: (id: string) => void
  onMapClick?: (click: MapClick) => void
  /** A right click, or a long press on a touch screen, whatever the tool. */
  onMapInspect?: (click: MapClick) => void
  /** MapLibre could not start (no WebGL2): the page drops what only a map can fill. */
  onUnavailable?: () => void
  /** Zones being compared (section codes): outlined on the map. */
  compared?: string[]
}

function addLayers(map: maplibregl.Map, base: Base) {
  if (map.getSource('prices')) return
  map.addSource('prices', { type: 'geojson', data: EMPTY })
  map.addLayer({
    id: 'prices-fill',
    type: 'fill',
    source: 'prices',
    paint: { 'fill-color': fillColor([]), 'fill-opacity': 0.5 },
  })
  // The sections' own outlines: a commune is a patch of cells, a section a parcel of land.
  map.addLayer({
    id: 'prices-line',
    type: 'line',
    source: 'prices',
    layout: { visibility: 'none' },
    paint: { 'line-color': '#ffffff', 'line-opacity': 0.6, 'line-width': 0.8 },
  })
  map.addLayer({
    id: 'prices-compared',
    type: 'line',
    source: 'prices',
    filter: ['in', ['get', 'code'], ['literal', []]],
    paint: { 'line-color': '#ffffff', 'line-width': 2.5 },
  })
  map.addSource('ruler', { type: 'geojson', data: EMPTY })
  map.addLayer({
    id: 'ruler-line',
    type: 'line',
    source: 'ruler',
    filter: ['==', ['geometry-type'], 'LineString'],
    paint: { 'line-color': RULER, 'line-width': 2.5, 'line-dasharray': [2, 1] },
  })
  map.addLayer({
    id: 'ruler-points',
    type: 'circle',
    source: 'ruler',
    filter: ['==', ['geometry-type'], 'Point'],
    paint: {
      'circle-radius': 4,
      'circle-color': '#ffffff',
      'circle-stroke-color': RULER,
      'circle-stroke-width': 2,
    },
  })
  toggleBuildings(map, base === '3d')
}

/** Not gated on `isStyleLoaded()`, which stays false through every zoom (see CommuneMap). */
function paintPrices(map: maplibregl.Map, data: Choropleth | undefined, visible: boolean) {
  const source = map.getSource('prices') as maplibregl.GeoJSONSource | undefined
  if (!source) return
  source.setData(data && !data.tooWide ? data.geojson : EMPTY)
  const sections = data?.source === 'section'
  // A commune switches to its cells' own medians at street level; a section has only its own.
  const breaks = data?.breaks ?? []
  map.setPaintProperty(
    'prices-fill',
    'fill-color',
    sections ? sectionFill(breaks) : fillColor(breaks),
  )
  map.setLayoutProperty('prices-fill', 'visibility', visible ? 'visible' : 'none')
  map.setLayoutProperty('prices-line', 'visibility', visible && sections ? 'visible' : 'none')
  map.setLayoutProperty('prices-compared', 'visibility', visible && sections ? 'visible' : 'none')
}

/** Outlines the sections being compared. */
function outline(map: maplibregl.Map, compared: string[] = []) {
  if (!map.getLayer('prices-compared')) return
  map.setFilter('prices-compared', ['in', ['get', 'code'], ['literal', compared]])
}

const num = (v: unknown) =>
  v == null || v === '' || !Number.isFinite(Number(v)) ? null : Number(v)

/** The commune or section painted under a point of the screen, if any. */
function zoneAt(
  map: maplibregl.Map,
  point: maplibregl.PointLike | undefined,
  data: Choropleth | undefined,
  visible: boolean,
): MapZone | undefined {
  if (!point || !data || data.tooWide || !visible || !map.getLayer('prices-fill')) return
  const p = map.queryRenderedFeatures(point, { layers: ['prices-fill'] })[0]?.properties
  if (!p) return
  if (data.source === 'section')
    return typeof p.code === 'string'
      ? { source: 'section', code: p.code, label: String(p.label ?? p.code), value: num(p.value) }
      : undefined
  return typeof p.code_commune === 'string'
    ? {
        source: 'commune',
        code: p.code_commune,
        label: String(p.commune ?? p.code_commune),
        value: num(p.value),
      }
    : undefined
}

function paintRuler(map: maplibregl.Map, points: LngLat[]) {
  const source = map.getSource('ruler') as maplibregl.GeoJSONSource | undefined
  if (!source) return
  const features: Feature[] = points.map((p) => ({
    type: 'Feature',
    properties: {},
    geometry: { type: 'Point', coordinates: p },
  }))
  if (points.length > 1)
    features.push({
      type: 'Feature',
      properties: {},
      geometry: { type: 'LineString', coordinates: points },
    })
  source.setData({ type: 'FeatureCollection', features })
}

const PIN =
  'relative rounded-md border border-white/80 bg-accent-strong px-2 py-0.5 text-xs font-semibold whitespace-nowrap text-white shadow-md transition-transform ' +
  "after:absolute after:top-full after:left-1/2 after:-translate-x-1/2 after:border-x-[5px] after:border-t-[6px] after:border-x-transparent after:border-t-accent-strong after:content-[''] " +
  'hover:bg-accent-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white ' +
  'data-[on=true]:scale-110 data-[on=true]:bg-accent-hover data-[on=true]:ring-2 data-[on=true]:ring-white'

const GROUP =
  'grid size-7 place-items-center rounded-md border-2 border-white bg-accent-strong text-xs font-bold text-white shadow-md transition-transform ' +
  'hover:bg-accent-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white ' +
  'data-[on=true]:scale-110 data-[on=true]:bg-accent-hover data-[on=true]:ring-2 data-[on=true]:ring-white'

function bounds(map: maplibregl.Map): Bbox {
  const b = map.getBounds()
  return [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]
}

/**
 * The explorer's map: the €/m² choropleth under one price pill per ad of the
 * search, overlapping pills grouped into a red square with their count.
 *
 * A pin click puts the ad forward in the list, a second click (or a double
 * click) opens it; a group zooms in on its ads, or — ads at one address —
 * selects them all. Pins are buttons: Tab reaches them, Enter acts as a click.
 *
 * One map for the life of the view; loaded lazily, so the list view never
 * downloads MapLibre.
 */
export default function ResultsMap(props: ResultsMapProps) {
  const { pins, choropleth, layers, base, highlighted, selected, frame, tool, compared, pois } =
    props
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  // One marker per group on screen, keyed by its ads (ids, prices, places): a
  // group unchanged by a pan keeps its element, and with it the keyboard focus.
  const markers = useRef(new Map<string, maplibregl.Marker>())
  // Ad id → the marker that shows it (its own pin, or its group).
  const shown = useRef(new Map<string, HTMLElement>())
  const applied = useRef(base)
  // A first box has been framed (see the effect on `frame`).
  const flown = useRef(false)
  const online = useOnline()
  const [ready, setReady] = useState(false)
  const [unavailable, setUnavailable] = useState(false)
  const [ruler, setRuler] = useState<LngLat[]>([])
  const [rulerTool, setRulerTool] = useState(tool)
  // Leaving the ruler (or coming back to it) starts a new measure.
  if (rulerTool !== tool) {
    setRulerTool(tool)
    setRuler([])
  }
  // Read by the map's own listeners, which are attached once.
  const latest = useRef(props)
  useEffect(() => {
    latest.current = props
  })

  /** Lights up the markers of the hovered and selected ads. */
  const mark = useCallback(() => {
    const { highlighted: hot, selected: picked } = latest.current
    const lit = new Set<HTMLElement>()
    for (const id of [hot, ...picked]) {
      const el = id ? shown.current.get(id) : undefined
      if (el) lit.add(el)
    }
    for (const [id, el] of shown.current) {
      const on = lit.has(el)
      el.dataset.on = String(on)
      el.style.zIndex = on ? '2' : ''
      if (el.dataset.kind === 'pin') el.setAttribute('aria-pressed', String(picked.includes(id)))
    }
  }, [])

  /** A group: zoom in on its ads, or select them when no zoom can split them. */
  const spread = useCallback((members: MapListing[]) => {
    const map = mapRef.current
    if (!map) return
    const ids = members.map((m) => m.id)
    const box = new maplibregl.LngLatBounds()
    for (const m of members) box.extend([m.lng, m.lat])
    const oneAddress = members.every((m) => m.lng === members[0]!.lng && m.lat === members[0]!.lat)
    const zoom = map.getZoom()
    const camera = oneAddress
      ? undefined
      : map.cameraForBounds(box, { padding: 80, maxZoom: MAX_ZOOM })
    if (camera?.zoom !== undefined && camera.zoom > zoom + 0.5)
      map.fitBounds(box, { padding: 80, maxZoom: MAX_ZOOM })
    else latest.current.onSelect(ids)
  }, [])

  /** Groups the pins that overlap at this zoom and draws one marker per group. */
  const layout = useCallback(() => {
    const map = mapRef.current
    if (!map) return
    shown.current.clear()
    const { pins: all, layers: on } = latest.current
    const el = container.current
    const width = el?.clientWidth ?? 0
    const height = el?.clientHeight ?? 0
    const byId = new Map(all.map((p) => [p.id, p]))
    const points = (on.pins ? all : [])
      .map((p) => ({ id: p.id, ...map.project([p.lng, p.lat]) }))
      // jsdom lays nothing out: without a size, keep every pin.
      .filter(
        (p) =>
          !width ||
          !height ||
          (p.x > -MARGIN_PX &&
            p.x < width + MARGIN_PX &&
            p.y > -MARGIN_PX &&
            p.y < height + MARGIN_PX),
      )
    const kept = new Map<string, maplibregl.Marker>()
    for (const group of clusterPoints(points)) {
      const members = group.ids.map((id) => byId.get(id)!)
      const key = members.map((m) => `${m.id}:${m.price}:${m.lng}:${m.lat}`).join('|')
      const reused = markers.current.get(key)
      if (reused) {
        markers.current.delete(key)
        kept.set(key, reused)
        for (const id of group.ids) shown.current.set(id, reused.getElement())
        continue
      }
      const marker =
        members.length === 1
          ? pinMarker(members[0]!, () => {
              const { selected: now, onOpen, onSelect } = latest.current
              const id = members[0]!.id
              // Already the one selected: this second click opens it (a double click does both).
              if (now.length === 1 && now[0] === id) onOpen(id)
              else onSelect([id])
            })
          : groupMarker(members, () => spread(members))
      for (const id of group.ids) shown.current.set(id, marker.el)
      const lng = members.reduce((s, m) => s + m.lng, 0) / members.length
      const lat = members.reduce((s, m) => s + m.lat, 0) / members.length
      kept.set(
        key,
        new maplibregl.Marker({ element: marker.el, anchor: marker.anchor })
          .setLngLat([lng, lat])
          .addTo(map),
      )
    }
    // Groups that split, merged or left the screen.
    markers.current.forEach((m) => m.remove())
    markers.current = kept
    // For the end-to-end tests: how many ads the markers stand for, and how many markers.
    if (el) {
      el.dataset.pinned = String(points.length)
      el.dataset.markers = String(kept.size)
      el.dataset.zoom = map.getZoom().toFixed(1)
    }
    mark()
  }, [mark, spread])

  useEffect(() => {
    if (!container.current) return
    const map = startMap({
      container: container.current,
      style: styleFor(latest.current.base),
      bounds: FRANCE,
      maxZoom: 19,
      locale: LOCALE,
      attributionControl: { compact: true },
    })
    if (!map) {
      setUnavailable(true)
      latest.current.onUnavailable?.()
      return
    }
    mapRef.current = map
    // Top left, as on the mockup: zoom, compass, then « me localiser ».
    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'top-left')
    map.addControl(new maplibregl.GeolocateControl({ trackUserLocation: false }), 'top-left')
    const moved = () => {
      const box = bounds(map)
      // For the end-to-end tests: where a place of the map is on the screen.
      if (container.current) container.current.dataset.bbox = box.join(',')
      // And whether the map has reached the search's box (or been stopped on its way).
      if (flown.current && container.current) container.current.dataset.framed = 'true'
      latest.current.onMove(box, map.getZoom())
      layout()
    }
    let styled = false
    let patience: number | undefined
    map.on('style.load', () => {
      styled = true
      // A tile that never answers would hold the picture of France up for
      // good: past this delay the basemap fills in under the eyes (see CommuneMap).
      window.clearTimeout(patience)
      patience = window.setTimeout(() => setReady(true), TILES_PATIENCE_MS)
      addLayers(map, latest.current.base)
      const now = latest.current
      paintPrices(map, now.choropleth, now.layers.prices)
      outline(map, now.compared)
      moved()
    })
    // The picture of France fades out on the first complete draw: not on
    // `style.load`, which comes before any tile (see CommuneMap); at the
    // latest, TILES_PATIENCE_MS after it.
    map.on('load', () => setReady(true))
    // The style of an unreachable basemap never loads: swap in the plain
    // background. Not on a tile failing mid-zoom (see CommuneMap).
    let fellBack = false
    map.on('error', () => {
      if (fellBack || styled) return
      fellBack = true
      map.setStyle(blank(), { diff: false })
    })
    map.on('moveend', moved)
    map.on('resize', layout)
    /** Where the reader pointed: the place, the zoom, and the zone painted there. */
    const clickAt = (lngLat: maplibregl.LngLat, point?: maplibregl.Point): MapClick => {
      const { choropleth: prices, layers: on } = latest.current
      const zone = zoneAt(map, point, prices, on.prices)
      const at: MapClick = { lng: lngLat.lng, lat: lngLat.lat, zoom: map.getZoom() }
      return zone ? { ...at, zone } : at
    }
    map.on('click', (e: maplibregl.MapMouseEvent) => {
      const now = latest.current
      if (now.tool === 'measure') {
        setRuler((points) => [...points, [e.lngLat.lng, e.lngLat.lat]])
        return
      }
      if (now.selected.length) now.onSelect([])
      now.onMapClick?.(clickAt(e.lngLat, e.point))
    })
    // A right click; on a touch screen, a long press (iOS sends no contextmenu,
    // Android sends one after the press: it is not counted twice).
    let pressed = 0
    let press: { timer: ReturnType<typeof setTimeout>; x: number; y: number } | null = null
    const release = () => {
      if (press) clearTimeout(press.timer)
      press = null
    }
    map.on('contextmenu', (e: maplibregl.MapMouseEvent) => {
      e.originalEvent?.preventDefault()
      if (Date.now() - pressed < 1000) return
      latest.current.onMapInspect?.(clickAt(e.lngLat, e.point))
    })
    map.on('touchstart', (e: maplibregl.MapTouchEvent) => {
      release()
      // A second finger is a pinch, not a press.
      if ((e.originalEvent?.touches.length ?? 1) !== 1) return
      const { lngLat, point } = e
      press = {
        x: point.x,
        y: point.y,
        timer: setTimeout(() => {
          press = null
          pressed = Date.now()
          latest.current.onMapInspect?.(clickAt(lngLat, point))
        }, LONG_PRESS_MS),
      }
    })
    map.on('touchmove', (e: maplibregl.MapTouchEvent) => {
      if (press && Math.hypot(e.point.x - press.x, e.point.y - press.y) > LONG_PRESS_SLOP_PX)
        release()
    })
    map.on('touchend', release)
    map.on('touchcancel', release)
    map.on('idle', () => {
      if (!container.current || !map.getLayer('prices-fill')) return
      const drawn = map.queryRenderedFeatures({ layers: ['prices-fill'] }).length
      container.current.dataset.drawnCells = String(drawn)
    })
    return () => {
      window.clearTimeout(patience)
      release()
      markers.current.forEach((m) => m.remove())
      markers.current.clear()
      map.remove()
      mapRef.current = null
    }
  }, [layout])

  useEffect(() => {
    const map = mapRef.current
    if (!map || applied.current === base) return
    const was = applied.current
    applied.current = base
    switchBase(map, was, base)
  }, [base])

  useEffect(() => {
    const map = mapRef.current
    if (map) paintPrices(map, choropleth, layers.prices)
  }, [choropleth, layers.prices])

  useEffect(() => {
    const map = mapRef.current
    if (map) outline(map, compared)
  }, [compared])

  useEffect(() => layout(), [pins, layers.pins, layout])

  // « Gares et écoles »: small markers under the pins, named on hover.
  const showPois = layers.pois ?? false
  useEffect(() => {
    const map = mapRef.current
    if (!map || !showPois || !pois?.length) return
    const drawn = pois.map((p) =>
      new maplibregl.Marker({ element: poiMarker(p), anchor: 'center' })
        .setLngLat([p.lng, p.lat])
        .addTo(map),
    )
    return () => drawn.forEach((m) => m.remove())
  }, [pois, showPois])
  useEffect(() => mark(), [highlighted, selected, mark])

  // The first box waits for the first draw: the map draws France right under
  // the picture of France, which fades out without a jump, then flies to the
  // box. The boxes after it (a new search, a place) are framed at once.
  useEffect(() => {
    if (!frame || !ready) return
    // Clear of the search bar and the buttons above, the legend below — when
    // the map is tall enough to spare the room.
    const tall = (container.current?.clientHeight ?? 0) > 480
    const padding = tall ? { top: 160, bottom: 130, left: 60, right: 60 } : 40
    const duration = flown.current || reducedMotion() ? 0 : FIRST_FRAME_MS
    flown.current = true
    // Stryker disable next-line OptionalChaining: `ready` comes from the map's own events, so the map is there
    mapRef.current?.fitBounds(frame, { padding, maxZoom: 15, duration })
  }, [frame, ready])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    paintRuler(map, ruler)
    const canvas = map.getCanvas?.()
    if (canvas) canvas.style.cursor = tool === 'measure' ? 'crosshair' : ''
  }, [ruler, tool])

  return (
    // On a phone the top left belongs to the menu and the search bar: the
    // zoom, compass and location buttons move to the right edge (`!`: over
    // MapLibre's own stylesheet, which no layer holds).
    <div className="relative h-full w-full max-md:[&_.maplibregl-ctrl-top-left]:top-[40%]! max-md:[&_.maplibregl-ctrl-top-left]:right-0! max-md:[&_.maplibregl-ctrl-top-left]:left-auto!">
      <div
        ref={container}
        data-testid="results-map"
        data-prices={choropleth?.source}
        role="region"
        aria-label="Carte des annonces"
        className="h-full w-full"
        onKeyDown={(e) => {
          if (e.key === 'Escape' && ruler.length) setRuler([])
        }}
      />
      {tool === 'measure' && (
        <div
          role="status"
          className="absolute bottom-24 left-1/2 z-10 flex -translate-x-1/2 items-center gap-3 rounded-xl border border-line bg-bg/95 px-3 py-2 text-sm shadow-lg"
        >
          <span>
            Règle : <strong>{ruler.length > 1 ? formatDistance(pathLength(ruler)) : '—'}</strong>
          </span>
          <span className="text-muted">
            {ruler.length ? 'Cliquez pour prolonger' : 'Cliquez sur la carte pour mesurer'}
          </span>
          {ruler.length > 0 && (
            <button
              type="button"
              onClick={() => setRuler([])}
              className="rounded-md px-2 py-0.5 text-accent-fg hover:bg-panel-hover"
            >
              Effacer
            </button>
          )}
        </div>
      )}
      {ready && !online && <MapOfflineNotice className="absolute top-3 left-14 z-10" />}
      <MapPlaceholder offline={!online} leaving={ready} unavailable={unavailable} />
    </div>
  )
}

/** One ad: a price pill pointing down at it. */
/** A station (blue « G ») or a school (amber « É », « C » collège, « L » lycée). */
function poiMarker(p: MapPoi) {
  const el = document.createElement('span')
  const station = p.kind === 'station'
  const levels = p.levels ?? []
  el.dataset.kind = station ? 'station' : 'school'
  el.textContent = station
    ? 'G'
    : levels.includes('lycee')
      ? 'L'
      : levels.includes('college')
        ? 'C'
        : 'É'
  el.className = POI
  el.style.background = station ? '#1d4ed8' : '#b45309'
  el.setAttribute('role', 'img')
  el.setAttribute('aria-label', poiLabel(p))
  el.title = poiLabel(p)
  return el
}

const POI =
  'flex h-5 w-5 items-center justify-center rounded-full border-2 border-white text-[10px] font-bold text-white shadow'

function pinMarker(l: MapListing, onClick: () => void) {
  const el = document.createElement('button')
  el.type = 'button'
  el.dataset.kind = 'pin'
  el.className = PIN
  el.textContent = formatPrice(l.price, l.kind)
  el.setAttribute('aria-label', pinLabel(l))
  el.title = 'Clic : mettre en avant dans la liste · double clic : ouvrir la fiche'
  el.addEventListener('click', (e) => {
    e.stopPropagation()
    onClick()
  })
  // Not the map's double-click zoom.
  el.addEventListener('dblclick', (e) => {
    e.stopPropagation()
    e.preventDefault()
  })
  return { el, anchor: 'bottom' as const }
}

/** Ads whose pills would overlap: a red square with their count. */
function groupMarker(members: MapListing[], onClick: () => void) {
  const el = document.createElement('button')
  el.type = 'button'
  el.dataset.kind = 'group'
  el.className = GROUP
  el.textContent = String(members.length)
  const prices = members.map((m) => m.price).filter((p): p is number => p != null)
  const range =
    prices.length > 0
      ? ` de ${formatPrice(Math.min(...prices))} à ${formatPrice(Math.max(...prices))}`
      : ''
  el.setAttribute('aria-label', `${members.length} annonces regroupées${range}`)
  el.title = 'Zoomer sur ces annonces'
  el.addEventListener('click', (e) => {
    e.stopPropagation()
    onClick()
  })
  el.addEventListener('dblclick', (e) => {
    e.stopPropagation()
    e.preventDefault()
  })
  // Above its point, as a pill is: the overlap test measures both alike.
  return { el, anchor: 'bottom' as const }
}
