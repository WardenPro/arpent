import { describe, expect, it } from 'vitest'
import {
  area,
  bordersPath,
  chain,
  clipLine,
  clipRing,
  encode,
  landPath,
  mercator,
  simplify,
  WORLD,
} from './france-outline.mjs'

const BOX = [0, 0, 10, 10]

describe('mercator', () => {
  it('puts lon/lat on a world WORLD units wide, y down', () => {
    expect(mercator([0, 0])).toEqual([WORLD / 2, WORLD / 2])
    expect(mercator([180, 0])[0]).toBeCloseTo(WORLD)
    expect(mercator([0, 85.0511287798])[1]).toBeCloseTo(0, 3)
  })
})

describe('clipRing', () => {
  it('keeps the part of a ring inside the box', () => {
    const ring = clipRing(
      [
        [-5, -5],
        [5, -5],
        [5, 5],
        [-5, 5],
      ],
      BOX,
    )
    expect(area(ring)).toBe(25)
    expect(ring.every(([x, y]) => x >= 0 && x <= 10 && y >= 0 && y <= 10)).toBe(true)
  })

  it('drops a ring wholly outside', () => {
    expect(
      clipRing(
        [
          [20, 20],
          [30, 20],
          [30, 30],
        ],
        BOX,
      ),
    ).toEqual([])
  })
})

describe('clipLine', () => {
  it('cuts a line where it leaves and re-enters the box', () => {
    const pieces = clipLine(
      [
        [-5, 5],
        [5, 5],
        [5, 15],
        [8, 15],
        [8, 5],
      ],
      BOX,
    )
    expect(pieces).toEqual([
      [
        [0, 5],
        [5, 5],
        [5, 10],
      ],
      [
        [8, 10],
        [8, 5],
      ],
    ])
  })
})

describe('simplify', () => {
  it('drops the points within the tolerance, keeps the ends and the corners', () => {
    const line = [
      [0, 0],
      [5, 0.5],
      [10, 0],
      [10, 10],
    ]
    expect(simplify(line, 1)).toEqual([
      [0, 0],
      [10, 0],
      [10, 10],
    ])
    expect(simplify(line, 0.1)).toEqual(line)
  })
})

describe('chain', () => {
  it('joins the pieces that meet end to end, whichever way they run', () => {
    const joined = chain([
      [
        [0, 0],
        [1, 0],
      ],
      [
        [2, 0],
        [1, 0],
      ],
      [
        [5, 5],
        [6, 6],
      ],
    ])
    expect(joined).toHaveLength(2)
    expect(joined[0].map(([x]) => x).sort()).toEqual([0, 1, 2])
  })
})

describe('encode', () => {
  it('writes a move, then relative steps with the fewest separators', () => {
    expect(
      encode(
        [
          [10, 20],
          [13, 15],
          [13, 18],
        ],
        true,
      ),
    ).toBe('M10 20l3-5 0 3z')
    expect(
      encode(
        [
          [0, 0],
          [1, 1],
        ],
        false,
      ),
    ).toBe('M0 0l1 1')
  })
})

describe('paths', () => {
  const square = (lon, lat, size) => [
    [lon, lat],
    [lon + size, lat],
    [lon + size, lat + size],
    [lon, lat + size],
    [lon, lat],
  ]
  const [x0, y0] = mercator([-10, 55])
  const [x1, y1] = mercator([10, 40])
  const box = [x0, y0, x1, y1]

  it('keeps the land in the box, without the islets', () => {
    const features = [
      { geometry: { type: 'Polygon', coordinates: [square(0, 45, 2)] } },
      { geometry: { type: 'MultiPolygon', coordinates: [[square(5, 45, 0.001)]] } },
      { geometry: { type: 'Polygon', coordinates: [square(50, 45, 2)] } },
    ]
    const d = landPath(features, box)
    expect(d.match(/M/g)).toHaveLength(1)
    expect(d.endsWith('z')).toBe(true)
  })

  it('draws each border inside the box as one line', () => {
    const features = [
      {
        geometry: {
          type: 'MultiLineString',
          coordinates: [
            [
              [0, 45],
              [1, 46],
            ],
            [
              [1, 46],
              [2, 45],
            ],
          ],
        },
      },
      {
        geometry: {
          type: 'LineString',
          coordinates: [
            [50, 45],
            [51, 46],
          ],
        },
      },
    ]
    const d = bordersPath(features, box)
    expect(d.match(/M/g)).toHaveLength(1)
    expect(d).not.toContain('z')
  })
})
