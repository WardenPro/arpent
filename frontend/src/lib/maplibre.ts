import * as maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'
import type { Bbox } from '../api/map'
import { blank, liftDark } from '../features/map/basemap'
import { TILES_PATIENCE_MS } from '../features/map/MapPlaceholder'

/**
 * MapLibre, with its worker wired in. MapLibre 6 finds its worker next to its
 * own file at run time, which a bundler cannot see: the worker is never
 * emitted and every GeoJSON layer and vector tile silently fails to draw.
 * Vite bundles it here instead (`?worker&url`), from our own origin, which
 * the CSP's `worker-src 'self'` allows.
 */
maplibregl.setWorkerUrl(workerUrl)

export { maplibregl }

export function bounds(map: maplibregl.Map): Bbox {
  const b = map.getBounds()
  return [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]
}

/**
 * A map, or null when MapLibre cannot start in this browser. Its constructor
 * throws at once (a `GPUInitializationError` without WebGL2), before any
 * `error` listener can be attached: left alone, the exception escapes the
 * effect and takes the page down with it. The caller shows
 * `MapUnavailable` in its place instead.
 */
export function startMap(options: maplibregl.MapOptions): maplibregl.Map | null {
  try {
    const map = new maplibregl.Map(options)
    // Every map of the site: the dark plan made legible (see DARK_CONTRAST).
    map.on('style.load', () => liftDark(map))
    return map
  } catch (error) {
    console.warn('MapLibre ne démarre pas :', error)
    return null
  }
}

/** Rebuild overlays on each style load, reveal the map after its first complete draw. */
export function watchBasemap(
  map: maplibregl.Map,
  view?: { repaint: () => void; ready: () => void },
) {
  let awaitingStyle = true
  let patience: number | undefined
  map.on('style.load', () => {
    awaitingStyle = false
    if (!view) return
    // A tile that never answers must not leave the picture of France up forever.
    window.clearTimeout(patience)
    patience = window.setTimeout(view.ready, TILES_PATIENCE_MS)
    view.repaint()
  })
  if (view) map.on('load', view.ready)
  map.on('error', () => {
    // Only fall back once, never for a tile failing mid-zoom.
    if (!awaitingStyle) return
    awaitingStyle = false
    map.setStyle(blank(), { diff: false })
  })
  return () => window.clearTimeout(patience)
}
