import { describe, expect, it } from 'vitest'
import { COMMUNE_SPAN_DEG, communeZoom } from './zoom'

/** Degrees across a map of `px` pixels at `zoom` (MapLibre: 512 px at zoom 0). */
const lngSpan = (px: number, zoom: number) => (360 * px) / (512 * 2 ** zoom)

describe('communeZoom', () => {
  it('stays inside the 3° the server draws communes in', () => {
    expect(COMMUNE_SPAN_DEG).toBeLessThan(3)
    expect(lngSpan(1024, communeZoom(1024, 512, 0))).toBeCloseTo(COMMUNE_SPAN_DEG)
    expect(communeZoom(1024, 512, 0)).toBeCloseTo(Math.log2(288))
  })

  it('lets the width decide on a landscape map', () => {
    const zoom = communeZoom(1600, 900, 46, 2)
    expect(lngSpan(1600, zoom)).toBeCloseTo(2)
  })

  it('lets the height decide on a tall map, a degree of latitude being longer up north', () => {
    // At 60° a degree of latitude takes twice the pixels of a degree of longitude.
    const zoom = communeZoom(400, 1000, 60, 2)
    expect(lngSpan(1000, zoom) * Math.cos(Math.PI / 3)).toBeCloseTo(2)
    expect(lngSpan(400, zoom)).toBeLessThan(2)
    // Same map on the equator: the width (400 px) is then the longer side in degrees.
    expect(communeZoom(400, 1000, 0, 2)).toBeCloseTo(Math.log2((360 * 1000) / (512 * 2)))
  })
})
