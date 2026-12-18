import { useEffect, useRef, useState } from 'react'
import { formatDistance, poiLabel } from '../../lib/format'
import { maplibregl, startMap } from '../../lib/maplibre'
import { blank, styleFor } from '../map/basemap'
import { MapUnavailable } from '../map/MapUnavailable'
import { pinName, type Near } from './location'

const PIN = 'rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap shadow'
const HOME = `${PIN} bg-accent-strong text-white`
const PLACE = `${PIN} border border-line bg-bg text-fg`
/** The zoom of an ad alone, and the closest a framing may get: a few streets. */
const STREETS = 15

function pin(className: string, text: string, title: string): HTMLElement {
  const el = document.createElement('div')
  el.className = className
  el.textContent = text
  el.title = title
  return el
}

/**
 * The map of one ad: where it is, its nearest station and schools, framed
 * together. `interactive` is the large map (zoom, pan); the small one of the
 * page is a still picture, opened by the button laid over it.
 *
 * Loaded lazily, as the explorer's map: an ad page never downloads MapLibre
 * before it needs it.
 */
export default function LocationMap({
  lat,
  lng,
  places,
  interactive,
}: {
  lat: number
  lng: number
  places: Near[]
  interactive: boolean
}) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  const [unavailable, setUnavailable] = useState(false)

  useEffect(() => {
    const map = startMap({
      // Set by React before any effect runs.
      container: container.current!,
      // Stryker disable next-line StringLiteral: styleFor answers the plan for anything but 'satellite'
      style: styleFor('plan'),
      center: [lng, lat],
      zoom: STREETS,
      interactive,
      attributionControl: { compact: true },
    })
    if (!map) {
      setUnavailable(true)
      return
    }
    mapRef.current = map
    if (interactive) map.addControl(new maplibregl.NavigationControl({ showCompass: false }))
    // The style of an unreachable basemap never loads: the pins still draw,
    // on a plain background (see ResultsMap).
    let styled = false
    let fellBack = false
    map.on('style.load', () => {
      styled = true
    })
    map.on('error', () => {
      if (fellBack || styled) return
      fellBack = true
      map.setStyle(blank(), { diff: false })
    })
    return () => {
      mapRef.current = null
      map.remove()
    }
  }, [lat, lng, interactive])

  useEffect(() => {
    // The effect above has built it, effects run in order; unless it could not.
    const map = mapRef.current
    if (!map) return
    const box = new maplibregl.LngLatBounds([lng, lat], [lng, lat])
    const markers = places.map((p) => {
      box.extend([p.lng, p.lat])
      const el = pin(PLACE, pinName(p), `${poiLabel(p)} · ${formatDistance(p.distance_m)}`)
      return new maplibregl.Marker({ element: el }).setLngLat([p.lng, p.lat]).addTo(map)
    })
    // Last, so the ad's own pin is drawn over its neighbours.
    const home = pin(HOME, 'Ce bien', 'Ce bien')
    markers.push(new maplibregl.Marker({ element: home }).setLngLat([lng, lat]).addTo(map))
    if (places.length > 0) map.fitBounds(box, { padding: 40, maxZoom: STREETS, animate: false })
    return () => {
      for (const m of markers) m.remove()
    }
  }, [lat, lng, places, interactive])

  return (
    <div className="relative h-full w-full">
      <div ref={container} className="h-full w-full" />
      {unavailable && <MapUnavailable />}
    </div>
  )
}
