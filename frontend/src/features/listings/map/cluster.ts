/** A pin projected on the screen, in CSS pixels from the map's top-left corner. */
export interface ScreenPoint {
  id: string
  x: number
  y: number
}

/** One marker of the map: a single ad (`ids.length === 1`) or a group of them. */
export interface PinGroup {
  ids: string[]
  x: number
  y: number
}

/** The footprint of a price pill: two pills closer than this overlap. */
export interface PillSize {
  width: number
  height: number
}

/** « 698 000 € » in 12 px semibold, its padding and a little air around it. */
export const PILL: PillSize = { width: 84, height: 28 }

/**
 * Groups the pins whose price pills would overlap on screen.
 *
 * Greedy, in the order given: the first pin not yet grouped takes every
 * other free pin whose centre lies within one pill of its own (|dx| <
 * width, |dy| < height), and the group sits at its members' mean position.
 * The same pins in the same order always give the same groups, so a map
 * that pans back finds its markers as it left them. A grid of pill-sized
 * cells keeps it near linear: a neighbour is never further than the next
 * cell.
 */
export function clusterPoints(points: ScreenPoint[], size: PillSize = PILL): PinGroup[] {
  const { width, height } = size
  const cell = (p: ScreenPoint) => [Math.floor(p.x / width), Math.floor(p.y / height)] as const
  const grid = new Map<string, number[]>()
  points.forEach((p, i) => {
    const [gx, gy] = cell(p)
    const key = `${gx}:${gy}`
    const bucket = grid.get(key)
    if (bucket) bucket.push(i)
    else grid.set(key, [i])
  })
  const taken = new Uint8Array(points.length)
  const groups: PinGroup[] = []
  points.forEach((seed, i) => {
    if (taken[i]) return
    taken[i] = 1
    const members = [i]
    const [gx, gy] = cell(seed)
    for (let dx = -1; dx <= 1; dx++) {
      for (let dy = -1; dy <= 1; dy++) {
        for (const j of grid.get(`${gx + dx}:${gy + dy}`) ?? []) {
          const p = points[j]!
          if (taken[j] || Math.abs(p.x - seed.x) >= width || Math.abs(p.y - seed.y) >= height)
            continue
          taken[j] = 1
          members.push(j)
        }
      }
    }
    members.sort((a, b) => a - b)
    const n = members.length
    groups.push({
      ids: members.map((m) => points[m]!.id),
      x: members.reduce((s, m) => s + points[m]!.x, 0) / n,
      y: members.reduce((s, m) => s + points[m]!.y, 0) / n,
    })
  })
  return groups
}
