import { describe, expect, it } from 'vitest'
import { BORDERS, LAND, REGION, WORLD } from './franceOutline'
import { mercator, viewBox } from './mercator'

/** The absolute points of a path made of `M x y`, `l dx dy …` and `z`. */
function points(d: string): [number, number][] {
  const tokens = d.match(/[Mlz]|-?\d+/g) ?? []
  const out: [number, number][] = []
  let [x, y] = [0, 0]
  let start: [number, number] = [0, 0]
  let command = ''
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i]!
    if (t === 'z') {
      ;[x, y] = start
      continue
    }
    if (t === 'M' || t === 'l') {
      command = t
      continue
    }
    const [a, b] = [Number(t), Number(tokens[++i])]
    if (command === 'M') {
      ;[x, y] = [a, b]
      start = [a, b]
      command = 'l'
    } else [x, y] = [x + a, y + b]
    out.push([x, y])
  }
  return out
}

function extent(d: string) {
  const pts = points(d)
  return {
    minX: Math.min(...pts.map((p) => p[0])),
    maxX: Math.max(...pts.map((p) => p[0])),
    minY: Math.min(...pts.map((p) => p[1])),
    maxY: Math.max(...pts.map((p) => p[1])),
  }
}

describe('mercator', () => {
  it('maps lon/lat to Web Mercator, y down, on a world WORLD units wide', () => {
    expect(mercator(0, 0)).toEqual([WORLD / 2, WORLD / 2])
    expect(mercator(180, 0)[0]).toBeCloseTo(WORLD)
    expect(mercator(-90, 0)[0]).toBeCloseTo(WORLD / 4)
    // The edge of the square world MapLibre draws.
    const [, top] = mercator(0, 85.0511287798)
    expect(top).toBeCloseTo(0, 3)
    // Paris: north is up, and latitudes stretch away from the equator.
    const [x, y] = mercator(2.35, 48.86)
    expect(x).toBeCloseTo(50652.78, 1)
    expect(y).toBeCloseTo(34401.4, 0)
  })
})

describe('viewBox', () => {
  it('spans a lon/lat box from its north-west corner', () => {
    const box = viewBox([-180, -85.0511287798, 180, 85.0511287798]).split(' ').map(Number)
    expect(box).toHaveLength(4)
    expect(box[0]).toBeCloseTo(0)
    expect(box[1]).toBeCloseTo(0, 3)
    expect(box[2]).toBeCloseTo(WORLD)
    expect(box[3]).toBeCloseTo(WORLD, 3)
  })

  it('gives the size of a box away from the corner of the world', () => {
    const [x, y, width, height] = viewBox([-5.2, 41.3, 9.6, 51.1]).split(' ').map(Number)
    expect(x).toBeCloseTo(48555.56, 1)
    expect(y).toBeCloseTo(33433.56, 1)
    expect(width).toBeCloseTo(4111.11, 1)
    expect(height).toBeCloseTo(3948.37, 1)
  })
})

describe('franceOutline', () => {
  // The generator and the page must project alike, or the picture would not
  // sit under the map: the land runs to the box's edges east, north and south.
  it('is drawn in the projection of the page, out to the edges of its region', () => {
    const [west, south, east, north] = REGION
    const land = extent(LAND)
    expect(land.maxX).toBeCloseTo(mercator(east, 0)[0], -1)
    expect(land.minY).toBeCloseTo(mercator(0, north)[1], -1)
    expect(land.maxY).toBeCloseTo(mercator(0, south)[1], -1)
    // West of Ireland and of Portugal, only the sea.
    expect(land.minX).toBeGreaterThan(mercator(west, 0)[0])
    // And France is in it: Paris lies within the land's frame.
    const [x, y] = mercator(2.35, 48.86)
    expect(x).toBeGreaterThan(land.minX)
    expect(y).toBeLessThan(land.maxY)
  })

  it('has the land borders, inside the same region', () => {
    const borders = extent(BORDERS)
    expect(points(BORDERS).length).toBeGreaterThan(500)
    expect(borders.minX).toBeGreaterThanOrEqual(mercator(REGION[0], 0)[0] - 1)
    expect(borders.maxY).toBeLessThanOrEqual(mercator(0, REGION[1])[1] + 1)
  })
})
