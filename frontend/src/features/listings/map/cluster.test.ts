import { describe, expect, it } from 'vitest'
import { clusterPoints, PILL, type ScreenPoint } from './cluster'

const pt = (id: string, x: number, y: number): ScreenPoint => ({ id, x, y })

describe('clusterPoints', () => {
  it('keeps pins that do not overlap apart', () => {
    const groups = clusterPoints([pt('a', 0, 0), pt('b', 200, 0), pt('c', 0, 100)])
    expect(groups.map((g) => g.ids)).toEqual([['a'], ['b'], ['c']])
    expect(groups[1]).toEqual({ ids: ['b'], x: 200, y: 0 })
  })

  it('groups overlapping pins at their mean position', () => {
    const [group, ...rest] = clusterPoints([pt('a', 100, 100), pt('b', 140, 110)])
    expect(rest).toEqual([])
    expect(group).toEqual({ ids: ['a', 'b'], x: 120, y: 105 })
  })

  it('measures overlap as a pill, wider than tall', () => {
    // Side by side, closer than a pill's width: one group.
    expect(clusterPoints([pt('a', 0, 0), pt('b', PILL.width - 1, 0)])).toHaveLength(1)
    expect(clusterPoints([pt('a', 0, 0), pt('b', PILL.width, 0)])).toHaveLength(2)
    // Stacked: a pill's height is enough to read both.
    expect(clusterPoints([pt('a', 0, 0), pt('b', 0, PILL.height - 1)])).toHaveLength(1)
    expect(clusterPoints([pt('a', 0, 0), pt('b', 0, PILL.height)])).toHaveLength(2)
  })

  it('finds neighbours across grid cells, negative coordinates included', () => {
    // Either side of a cell boundary (x = 0 and y = 0), off the top-left of the screen.
    const groups = clusterPoints([pt('a', -2, -2), pt('b', 3, 3), pt('c', -500, -500)])
    expect(groups.map((g) => g.ids)).toEqual([['a', 'b'], ['c']])
  })

  it('stacks ads sharing one position (a blurred address) into one group', () => {
    const same = Array.from({ length: 5 }, (_, i) => pt(`s${i}`, 50, 50))
    const [group] = clusterPoints(same)
    expect(group).toEqual({ ids: ['s0', 's1', 's2', 's3', 's4'], x: 50, y: 50 })
  })

  it('is greedy from the first pin, in the order given, and deterministic', () => {
    // b overlaps a and c, but a and c do not overlap each other: a takes b.
    const input = [pt('a', 0, 0), pt('b', 60, 0), pt('c', 120, 0)]
    expect(clusterPoints(input).map((g) => g.ids)).toEqual([['a', 'b'], ['c']])
    expect(clusterPoints(input)).toEqual(clusterPoints(input))
    // Members keep the input order whatever cell they were found in.
    const scattered = [pt('z', 10, 10), pt('y', -10, -10), pt('x', 30, 5)]
    expect(clusterPoints(scattered)[0]?.ids).toEqual(['z', 'y', 'x'])
  })

  it('accounts for every pin exactly once', () => {
    const many = Array.from({ length: 400 }, (_, i) => pt(`p${i}`, (i * 37) % 900, (i * 53) % 600))
    const ids = clusterPoints(many).flatMap((g) => g.ids)
    expect(ids).toHaveLength(400)
    expect(new Set(ids).size).toBe(400)
  })

  it('takes a custom pill size, and nothing for no pins', () => {
    expect(clusterPoints([])).toEqual([])
    expect(clusterPoints([pt('a', 0, 0), pt('b', 30, 0)], { width: 20, height: 20 })).toHaveLength(
      2,
    )
  })
})
