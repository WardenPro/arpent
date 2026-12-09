import { validateStyleMin } from '@maplibre/maplibre-gl-style-spec'
import { describe, expect, it } from 'vitest'
import { cityName } from './links'
import { fillColor, legendClasses, MISSING, PALETTE, STREET_ZOOM } from './palette'

describe('map palette', () => {
  it('has one legend class per colour in use', () => {
    expect(legendClasses([], false)).toEqual([])
    expect(legendClasses([])).toEqual([{ color: PALETTE[0], from: null, to: null }])
    expect(legendClasses([10, 20])).toEqual([
      { color: PALETTE[0], from: null, to: 10 },
      { color: PALETTE[1], from: 10, to: 20 },
      { color: PALETTE[2], from: 20, to: null },
    ])
  })

  it('paints communes, then cells at street level, grey when unknown', () => {
    const expr = fillColor([10, 20]) as unknown[]
    expect(expr.slice(0, 2)).toEqual(['step', ['zoom']])
    expect(expr[3]).toBe(STREET_ZOOM)
    const commune = expr[2] as unknown[]
    expect(commune[1]).toEqual(['==', ['get', 'value'], null])
    expect(commune[2]).toBe(MISSING)
    expect((expr[4] as unknown[])[1]).toEqual(['==', ['get', 'cell_value'], null])
    expect(((fillColor([]) as unknown[])[2] as unknown[])[3]).toBe(PALETTE[0])
  })

  it('is an expression MapLibre accepts, whatever the number of classes', () => {
    // A rejected paint expression drops the layer silently in the browser.
    for (const breaks of [[], [2400], [10, 20, 30, 40, 50]]) {
      const style = {
        version: 8 as const,
        sources: {
          c: { type: 'geojson' as const, data: { type: 'FeatureCollection', features: [] } },
        },
        layers: [
          {
            id: 'f',
            type: 'fill' as const,
            source: 'c',
            paint: { 'fill-color': fillColor(breaks) },
          },
        ],
      }
      expect(validateStyleMin(style as never), JSON.stringify(breaks)).toEqual([])
    }
  })

  it('links an arrondissement to its city', () => {
    expect(cityName('Paris 15e Arrondissement')).toBe('Paris')
    expect(cityName('Lyon 1er arrondissement')).toBe('Lyon')
    expect(cityName('La Ciotat')).toBe('La Ciotat')
  })
})
