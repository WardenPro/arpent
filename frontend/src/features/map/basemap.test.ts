import { afterEach, describe, expect, it, vi } from 'vitest'
import { applyTheme } from '../../lib/theme'
import type { maplibregl } from '../../lib/maplibre'
import { blank, DARK_CONTRAST, liftDark } from './basemap'

afterEach(() => applyTheme('dark'))

describe('blank', () => {
  it('is a plain ground in the shade of the theme, for when the basemap cannot load', () => {
    applyTheme('dark')
    expect(blank()).toEqual({
      version: 8,
      sources: {},
      layers: [{ id: 'blank', type: 'background', paint: { 'background-color': '#202020' } }],
    })
    applyTheme('light')
    expect(blank().layers).toEqual([
      { id: 'blank', type: 'background', paint: { 'background-color': '#f8f4f0' } },
    ])
  })
})

describe('DARK_CONTRAST', () => {
  it('pins the palette of the dark plan: a change of tone is a choice, seen in review', () => {
    expect(DARK_CONTRAST).toMatchInlineSnapshot(`
      {
        "boundary_country_z0-4": {
          "line-color": "#6a6a6a",
        },
        "boundary_country_z5-": {
          "line-color": "#6a6a6a",
        },
        "boundary_state": {
          "line-color": "#5a5a5a",
        },
        "building": {
          "fill-color": "#1c1c1c",
          "fill-outline-color": "#2c2c2c",
        },
        "highway_major_casing": {
          "line-color": "#5c5c5c",
        },
        "highway_major_inner": {
          "line-color": "#464646",
        },
        "highway_major_subtle": {
          "line-color": "#4a4a4a",
        },
        "highway_minor": {
          "line-color": "#3a3a3a",
          "line-opacity": 1,
        },
        "highway_motorway_casing": {
          "line-color": "#7a7a7a",
        },
        "highway_motorway_inner": {
          "line-color": [
            "interpolate",
            [
              "linear",
            ],
            [
              "zoom",
            ],
            5.8,
            "hsla(0,0%,85%,0.53)",
            6,
            "#585858",
          ],
        },
        "highway_motorway_subtle": {
          "line-color": "#4a4a4a",
        },
        "highway_name_motorway": {
          "text-color": "#c4c4c4",
        },
        "highway_name_other": {
          "text-color": "#b4b4b4",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "highway_path": {
          "line-color": "#3d3d42",
        },
        "landcover_wood": {
          "fill-color": "#172219",
        },
        "landuse_park": {
          "fill-color": "#172219",
        },
        "place_city": {
          "text-color": "#ececec",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "place_city_large": {
          "text-color": "#ececec",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "place_country_major": {
          "text-color": "#ececec",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "place_country_minor": {
          "text-color": "#d6d6d6",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "place_country_other": {
          "text-color": "#d6d6d6",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "place_other": {
          "text-color": "#b8b8b8",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "place_state": {
          "text-color": "#d6d6d6",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "place_suburb": {
          "text-color": "#b8b8b8",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "place_town": {
          "text-color": "#d6d6d6",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "place_village": {
          "text-color": "#d6d6d6",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "railway": {
          "line-color": "#555555",
        },
        "railway_minor": {
          "line-color": "#555555",
        },
        "railway_transit": {
          "line-color": "#555555",
        },
        "water": {
          "fill-color": "#1c2a3d",
        },
        "water_name": {
          "text-color": "#8fb0d8",
          "text-halo-blur": 0.5,
          "text-halo-color": "rgba(0,0,0,0.9)",
          "text-halo-width": 1.5,
        },
        "waterway": {
          "line-color": "#1c2a3d",
        },
      }
    `)
  })
})

describe('liftDark', () => {
  const fakeMap = (ids: string[]) => {
    const setPaintProperty = vi.fn()
    const map = {
      getLayer: (id: string) => (ids.includes(id) ? { id } : undefined),
      setPaintProperty,
    }
    return { map: map as unknown as maplibregl.Map, setPaintProperty }
  }

  it('lifts the streets, names and water of the dark plan, layer by layer', () => {
    applyTheme('dark')
    const { map, setPaintProperty } = fakeMap(Object.keys(DARK_CONTRAST))
    liftDark(map)
    const calls = Object.values(DARK_CONTRAST).reduce(
      (n, paint) => n + Object.keys(paint).length,
      0,
    )
    expect(setPaintProperty).toHaveBeenCalledTimes(calls)
    expect(setPaintProperty).toHaveBeenCalledWith('highway_minor', 'line-color', '#3a3a3a')
    expect(setPaintProperty).toHaveBeenCalledWith('place_town', 'text-color', '#d6d6d6')
    expect(setPaintProperty).toHaveBeenCalledWith('water', 'fill-color', '#1c2a3d')
  })

  it('skips a layer the style no longer has', () => {
    applyTheme('dark')
    const { map, setPaintProperty } = fakeMap(['water'])
    liftDark(map)
    expect(setPaintProperty.mock.calls).toEqual([['water', 'fill-color', '#1c2a3d']])
  })

  it('leaves the light plan as it is', () => {
    applyTheme('light')
    const { map, setPaintProperty } = fakeMap(Object.keys(DARK_CONTRAST))
    liftDark(map)
    expect(setPaintProperty).not.toHaveBeenCalled()
  })
})
