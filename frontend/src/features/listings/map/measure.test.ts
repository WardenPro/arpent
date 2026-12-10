import { describe, expect, it } from 'vitest'
import { distance, pathLength, type LngLat } from './measure'

const PARIS: LngLat = [2.3522, 48.8566]
const LYON: LngLat = [4.8357, 45.764]

describe('ruler', () => {
  it('measures great-circle distances', () => {
    expect(distance(PARIS, LYON) / 1000).toBeCloseTo(391.5, 0)
    expect(distance(PARIS, PARIS)).toBe(0)
    // One minute of latitude is a nautical mile, give or take the Earth's flattening.
    expect(distance([0, 45], [0, 45 + 1 / 60])).toBeCloseTo(1853, -1)
  })

  it('adds up the legs of a broken line', () => {
    expect(pathLength([])).toBe(0)
    expect(pathLength([PARIS])).toBe(0)
    expect(pathLength([PARIS, LYON, PARIS])).toBeCloseTo(2 * distance(PARIS, LYON), 6)
  })
})
