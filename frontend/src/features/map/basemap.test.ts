import { afterEach, describe, expect, it } from 'vitest'
import { applyTheme } from '../../lib/theme'
import { blank } from './basemap'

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
