import type { StyleSpecification } from '@maplibre/maplibre-gl-style-spec'
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import type { ListingCard } from '../../api/client'
import { MapOfflineNotice, MapSkeleton } from '../../components/MapSkeleton'
import { formatPrice } from '../../lib/format'
import { maplibregl } from '../../lib/maplibre'
import { readTheme } from '../../lib/theme'
import { useOnline } from '../../lib/useOnline'

// Same keyless basemaps as the legacy map (arpent/web/static/map.js).
const STYLES = {
  dark: 'https://tiles.openfreemap.org/styles/dark',
  light: 'https://tiles.openfreemap.org/styles/liberty',
}

// As on the Carte page: when the basemap host is unreachable, the price pills
// still draw, on a plain background rather than on nothing.
const BLANK: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: 'blank', type: 'background', paint: { 'background-color': '#202020' } }],
}

const FRANCE: [number, number, number, number] = [-5.2, 41.3, 9.6, 51.1]

/**
 * The « Carte » view of the explorer: the loaded results as price pills.
 * Only what the list has loaded is drawn — the full choropleth map, with
 * every commune, is the Carte page (Lot 6). Loaded lazily, so the list view
 * never downloads MapLibre.
 *
 * One map for the life of the view: the pins follow the listings, the camera
 * follows the reader. It frames the results only when they are a new search —
 * « Afficher plus » appends a page, a refetch brings the same ads back, and
 * neither may throw away the zoom the reader chose.
 */
export default function ResultsMap({ listings }: { listings: ListingCard[] }) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  // The first ad framed: a different one means a different search.
  const framed = useRef<string | null>(null)
  const navigate = useNavigate()
  const online = useOnline()
  const [ready, setReady] = useState(false)

  useEffect(() => {
    if (!container.current) return
    const map = new maplibregl.Map({
      container: container.current,
      style: STYLES[readTheme() === 'light' ? 'light' : 'dark'],
      bounds: FRANCE,
      attributionControl: { compact: true },
    })
    mapRef.current = map
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
    let styled = false
    map.on('style.load', () => {
      styled = true
      setReady(true)
    })
    map.on('load', () => setReady(true))
    // The style of an unreachable basemap never loads: swap in the plain
    // background. Not on a tile failing mid-zoom, which also leaves
    // isStyleLoaded() false under a basemap that is on screen.
    let fellBack = false
    map.on('error', () => {
      if (fellBack || styled) return
      fellBack = true
      map.setStyle(BLANK, { diff: false })
    })
    return () => {
      map.remove()
      mapRef.current = null
      framed.current = null
    }
  }, [])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const placed = listings.filter((l) => l.lat != null && l.lng != null)
    const markers = placed.map((l) => {
      const el = document.createElement('button')
      el.type = 'button'
      el.className =
        'rounded-full bg-accent-strong px-2 py-0.5 text-xs font-semibold text-white shadow hover:bg-accent-hover'
      el.textContent = formatPrice(l.price, l.kind)
      el.setAttribute('aria-label', `${l.title ?? 'Annonce'} — ${el.textContent}`)
      el.addEventListener('click', () => navigate(`/annonces/${encodeURIComponent(l.id)}`))
      return new maplibregl.Marker({ element: el }).setLngLat([l.lng!, l.lat!]).addTo(map)
    })
    const first = placed[0]?.id ?? null
    if (first !== null && first !== framed.current) {
      const bounds = new maplibregl.LngLatBounds()
      for (const l of placed) bounds.extend([l.lng!, l.lat!])
      map.fitBounds(bounds, { padding: 60, maxZoom: 14, duration: 0 })
    }
    framed.current = first
    return () => markers.forEach((m) => m.remove())
  }, [listings, navigate])

  return (
    <div className="relative h-full min-h-[480px] w-full">
      <div
        ref={container}
        data-testid="results-map"
        className="h-full w-full rounded-xl border border-line"
      />
      {ready && !online && <MapOfflineNotice className="absolute top-3 left-3 z-10" />}
      {!ready && (
        <MapSkeleton
          className="absolute inset-0 z-10 rounded-xl border border-line"
          offline={!online}
        />
      )}
    </div>
  )
}
