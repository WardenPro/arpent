import type { StyleSpecification } from '@maplibre/maplibre-gl-style-spec'
import type { Bbox } from '../../api/map'
import type { maplibregl } from '../../lib/maplibre'
import { readTheme } from '../../lib/theme'

/**
 * The basemaps of the Carte page and of the explorer's map view: keyless, as
 * on the legacy map (arpent/web/static/map.js) — OpenFreeMap for the plan,
 * Esri World Imagery for the satellite. No Mapbox token anywhere.
 */
export type Base = 'plan' | 'satellite' | '3d'

export const PLAN = {
  dark: 'https://tiles.openfreemap.org/styles/dark',
  light: 'https://tiles.openfreemap.org/styles/liberty',
}

export const SATELLITE: StyleSpecification = {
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
// In the theme's own shade: a dark slab in a light page reads as a fault.
const GROUND = { dark: '#202020', light: '#f8f4f0' }

export function blank(): StyleSpecification {
  const color = GROUND[readTheme()]
  return {
    version: 8,
    sources: {},
    layers: [{ id: 'blank', type: 'background', paint: { 'background-color': color } }],
  }
}

export const FRANCE: Bbox = [-5.2, 41.3, 9.6, 51.1]

export function styleFor(base: Base) {
  return base === 'satellite' ? SATELLITE : PLAN[readTheme() === 'light' ? 'light' : 'dark']
}

/**
 * OpenFreeMap's vector source carries building heights; the satellite style
 * has no vector source, so there 3D is the tilt alone.
 */
export function toggleBuildings(map: maplibregl.Map, on: boolean) {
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
 * Plan and 3D share a basemap: only the buildings and the tilt change. A real
 * style swap is not diffed, so `style.load` fires and the caller's layers
 * return.
 */
export function switchBase(map: maplibregl.Map, was: Base, base: Base) {
  if ((was === 'satellite') !== (base === 'satellite'))
    map.setStyle(styleFor(base), { diff: false })
  else toggleBuildings(map, base === '3d')
  map.easeTo({ pitch: base === '3d' ? 60 : 0, duration: 600 })
}
