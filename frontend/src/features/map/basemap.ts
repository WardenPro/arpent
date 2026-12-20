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

export const BASES: [Base, string][] = [
  ['plan', 'Plan'],
  ['satellite', 'Satellite'],
  ['3d', '3D'],
]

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

/**
 * OpenFreeMap's Dark is near black on black: streets a few shades off the
 * ground, place names at 40 % grey, water darker than the land. Over it our
 * pins and prices float on nothing. Lifted here, layer by layer, still dark
 * but legible: streets in steps of grey by rank, names light on a black halo,
 * water a dark blue, parks a dark green. Ids of the style as published
 * (hyperknot/openfreemap-styles, styles/dark); one it no longer has is skipped.
 */
const HALO = { 'text-halo-color': 'rgba(0,0,0,0.9)', 'text-halo-width': 1.5, 'text-halo-blur': 0.5 }
const PLACE = { 'text-color': '#d6d6d6', ...HALO }
const WATER = '#1c2a3d'
const GREEN = '#172219'
export const DARK_CONTRAST: Record<string, Record<string, unknown>> = {
  water: { 'fill-color': WATER },
  waterway: { 'line-color': WATER },
  water_name: { 'text-color': '#8fb0d8', ...HALO },
  landuse_park: { 'fill-color': GREEN },
  landcover_wood: { 'fill-color': GREEN },
  building: { 'fill-color': '#1c1c1c', 'fill-outline-color': '#2c2c2c' },
  highway_path: { 'line-color': '#3d3d42' },
  highway_minor: { 'line-color': '#3a3a3a', 'line-opacity': 1 },
  highway_major_casing: { 'line-color': '#5c5c5c' },
  highway_major_inner: { 'line-color': '#464646' },
  highway_major_subtle: { 'line-color': '#4a4a4a' },
  highway_motorway_casing: { 'line-color': '#7a7a7a' },
  highway_motorway_inner: {
    'line-color': ['interpolate', ['linear'], ['zoom'], 5.8, 'hsla(0,0%,85%,0.53)', 6, '#585858'],
  },
  highway_motorway_subtle: { 'line-color': '#4a4a4a' },
  railway_transit: { 'line-color': '#555555' },
  railway_minor: { 'line-color': '#555555' },
  railway: { 'line-color': '#555555' },
  highway_name_other: { 'text-color': '#b4b4b4', ...HALO },
  highway_name_motorway: { 'text-color': '#c4c4c4' },
  boundary_state: { 'line-color': '#5a5a5a' },
  'boundary_country_z0-4': { 'line-color': '#6a6a6a' },
  'boundary_country_z5-': { 'line-color': '#6a6a6a' },
  place_other: { ...PLACE, 'text-color': '#b8b8b8' },
  place_suburb: { ...PLACE, 'text-color': '#b8b8b8' },
  place_village: PLACE,
  place_town: PLACE,
  place_city: { ...PLACE, 'text-color': '#ececec' },
  place_city_large: { ...PLACE, 'text-color': '#ececec' },
  place_state: PLACE,
  place_country_other: PLACE,
  place_country_minor: PLACE,
  place_country_major: { ...PLACE, 'text-color': '#ececec' },
}

/** On each `style.load` of the dark plan: see DARK_CONTRAST. */
export function liftDark(map: maplibregl.Map) {
  if (readTheme() !== 'dark') return
  for (const [id, paint] of Object.entries(DARK_CONTRAST)) {
    if (!map.getLayer(id)) continue
    for (const [prop, value] of Object.entries(paint))
      map.setPaintProperty(id, prop as never, value as never)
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
