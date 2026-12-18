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
