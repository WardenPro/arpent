import * as maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'
import { liftDark } from '../features/map/basemap'

/**
 * MapLibre, with its worker wired in. MapLibre 6 finds its worker next to its
 * own file at run time, which a bundler cannot see: the worker is never
 * emitted and every GeoJSON layer and vector tile silently fails to draw.
 * Vite bundles it here instead (`?worker&url`), from our own origin, which
 * the CSP's `worker-src 'self'` allows.
 */
maplibregl.setWorkerUrl(workerUrl)

export { maplibregl }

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
