import * as maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'

/**
 * MapLibre, with its worker wired in. MapLibre 6 finds its worker next to its
 * own file at run time, which a bundler cannot see: the worker is never
 * emitted and every GeoJSON layer and vector tile silently fails to draw.
 * Vite bundles it here instead (`?worker&url`), from our own origin, which
 * the CSP's `worker-src 'self'` allows.
 */
maplibregl.setWorkerUrl(workerUrl)

export { maplibregl }
