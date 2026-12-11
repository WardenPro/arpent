#!/usr/bin/env node
// Writes src/features/map/franceOutline.ts: the land and the land borders around
// France, as SVG paths, for the picture the Carte page shows while its map loads
// (MapPlaceholder). From Natural Earth 1:10m (public domain), downloaded first:
//
//   curl -LO https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_land.geojson
//   curl -LO https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_0_boundary_lines_land.geojson
//   node scripts/france-outline.mjs ne_10m_land.geojson ne_10m_admin_0_boundary_lines_land.geojson
//
// The paths are in Web Mercator, MapLibre's projection, on a world WORLD units
// wide, so that the picture lands exactly where the map then draws.
import { readFileSync, writeFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

export const WORLD = 100000
// Lon/lat box kept: wider than France, for a wide or a tall screen, whose map
// shows more than the box it was asked to fit.
export const REGION = [-14, 36, 18, 56]
// Simplification, in WORLD units: about a pixel at the map's opening zoom.
export const TOLERANCE = 6
// Islets under this area (WORLD units², a few pixels) are left out.
export const MIN_AREA = 200

/** Web Mercator, y pointing down, on a world WORLD units wide. */
export function mercator([lon, lat]) {
  const phi = (lat * Math.PI) / 180
  return [
    ((lon + 180) / 360) * WORLD,
    ((1 - Math.log(Math.tan(Math.PI / 4 + phi / 2)) / Math.PI) / 2) * WORLD,
  ]
}

/** A ring clipped to a box (Sutherland–Hodgman): edges along the box are harmless when filled. */
export function clipRing(ring, [x0, y0, x1, y1]) {
  const edges = [
    [(p) => p[0] >= x0, (a, b) => at(a, b, (x0 - a[0]) / (b[0] - a[0]))],
    [(p) => p[0] <= x1, (a, b) => at(a, b, (x1 - a[0]) / (b[0] - a[0]))],
    [(p) => p[1] >= y0, (a, b) => at(a, b, (y0 - a[1]) / (b[1] - a[1]))],
    [(p) => p[1] <= y1, (a, b) => at(a, b, (y1 - a[1]) / (b[1] - a[1]))],
  ]
  let out = ring
  for (const [inside, cross] of edges) {
    const pts = out
    out = []
    for (let i = 0; i < pts.length; i++) {
      const cur = pts[i]
      const prev = pts[(i + pts.length - 1) % pts.length]
      if (inside(cur)) {
        if (!inside(prev)) out.push(cross(prev, cur))
        out.push(cur)
      } else if (inside(prev)) out.push(cross(prev, cur))
    }
    if (out.length === 0) break
  }
  return out
}

function at(a, b, t) {
  return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]
}

/** The pieces of a line inside a box (Liang–Barsky on each segment). */
export function clipLine(line, [x0, y0, x1, y1]) {
  const pieces = []
  let piece = []
  for (let i = 1; i < line.length; i++) {
    const [a, b] = [line[i - 1], line[i]]
    const dx = b[0] - a[0]
    const dy = b[1] - a[1]
    let t0 = 0
    let t1 = 1
    const bounds = [
      [-dx, a[0] - x0],
      [dx, x1 - a[0]],
      [-dy, a[1] - y0],
      [dy, y1 - a[1]],
    ]
    let visible = true
    for (const [p, q] of bounds) {
      if (p === 0) {
        if (q < 0) visible = false
      } else {
        const t = q / p
        if (p < 0) t0 = Math.max(t0, t)
        else t1 = Math.min(t1, t)
      }
    }
    if (!visible || t0 > t1) {
      if (piece.length > 1) pieces.push(piece)
      piece = []
      continue
    }
    if (piece.length === 0 || t0 > 0) {
      if (piece.length > 1) pieces.push(piece)
      piece = [at(a, b, t0)]
    }
    piece.push(at(a, b, t1))
    if (t1 < 1) {
      pieces.push(piece)
      piece = []
    }
  }
  if (piece.length > 1) pieces.push(piece)
  return pieces
}

/** Douglas–Peucker, without recursion: a continent's coast runs to six digits of points. */
export function simplify(points, tolerance) {
  if (points.length < 3) return points
  const keep = new Uint8Array(points.length)
  keep[0] = keep[points.length - 1] = 1
  const stack = [[0, points.length - 1]]
  while (stack.length) {
    const [first, last] = stack.pop()
    let worst = 0
    let index = -1
    for (let i = first + 1; i < last; i++) {
      const d = distance(points[i], points[first], points[last])
      if (d > worst) {
        worst = d
        index = i
      }
    }
    if (worst > tolerance) {
      keep[index] = 1
      stack.push([first, index], [index, last])
    }
  }
  return points.filter((_, i) => keep[i])
}

function distance(p, a, b) {
  const dx = b[0] - a[0]
  const dy = b[1] - a[1]
  const len = Math.hypot(dx, dy)
  if (len === 0) return Math.hypot(p[0] - a[0], p[1] - a[1])
  return Math.abs(dy * p[0] - dx * p[1] + b[0] * a[1] - b[1] * a[0]) / len
}

export function area(ring) {
  let sum = 0
  for (let i = 0; i < ring.length; i++) {
    const [a, b] = [ring[i], ring[(i + 1) % ring.length]]
    sum += a[0] * b[1] - b[0] * a[1]
  }
  return Math.abs(sum) / 2
}

/** Whole units, without the repeats rounding leaves. */
function round(points) {
  const out = []
  for (const [x, y] of points) {
    const p = [Math.round(x), Math.round(y)]
    const last = out[out.length - 1]
    if (!last || last[0] !== p[0] || last[1] !== p[1]) out.push(p)
  }
  return out
}

/** `M x y l dx dy …` with the shortest separators SVG allows; `z` closes a ring. */
export function encode(points, closed) {
  const nums = []
  for (let i = 1; i < points.length; i++)
    nums.push(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1])
  const join = (list) => list.map((n, i) => (i > 0 && n >= 0 ? ` ${n}` : `${n}`)).join('')
  return `M${join(points[0])}l${join(nums)}${closed ? 'z' : ''}`
}

function polygons(geometry) {
  if (geometry.type === 'Polygon') return [geometry.coordinates]
  if (geometry.type === 'MultiPolygon') return geometry.coordinates
  return []
}

function lines(geometry) {
  if (geometry.type === 'LineString') return [geometry.coordinates]
  if (geometry.type === 'MultiLineString') return geometry.coordinates
  return []
}

export function landPath(features, box) {
  const out = []
  for (const f of features)
    for (const polygon of polygons(f.geometry))
      for (const ring of polygon) {
        const clipped = clipRing(ring.slice(0, -1).map(mercator), box)
        if (clipped.length < 3) continue
        const pts = round(simplify([...clipped, clipped[0]], TOLERANCE).slice(0, -1))
        if (pts.length >= 3 && area(pts) >= MIN_AREA) out.push(encode(pts, true))
      }
  return out.join('')
}

/**
 * Lines that meet end to end, joined: Natural Earth cuts each border into
 * hundreds of pieces, and each would cost a move and two kept ends.
 */
export function chain(pieces) {
  const key = ([x, y]) => `${Math.round(x)} ${Math.round(y)}`
  const ends = new Map()
  const at = (k) => ends.get(k) ?? ends.set(k, new Set()).get(k)
  pieces.forEach((p, i) => {
    at(key(p[0])).add(i)
    at(key(p[p.length - 1])).add(i)
  })
  const used = new Set()
  const take = (k) => {
    for (const i of ends.get(k) ?? []) if (!used.has(i)) return i
    return -1
  }
  const grow = (line) => {
    for (let i = take(key(line[line.length - 1])); i >= 0; i = take(key(line[line.length - 1]))) {
      used.add(i)
      const p = pieces[i]
      const next = key(p[0]) === key(line[line.length - 1]) ? p : [...p].reverse()
      line.push(...next.slice(1))
    }
    return line
  }
  const out = []
  pieces.forEach((p, i) => {
    if (used.has(i)) return
    used.add(i)
    out.push(grow(grow([...p]).reverse()))
  })
  return out
}

export function bordersPath(features, box) {
  const pieces = []
  for (const f of features)
    for (const line of lines(f.geometry)) pieces.push(...clipLine(line.map(mercator), box))
  const out = []
  for (const line of chain(pieces)) {
    const pts = round(simplify(line, TOLERANCE))
    if (pts.length >= 2) out.push(encode(pts, false))
  }
  return out.join('')
}

function main([landFile, bordersFile, outFile = 'src/features/map/franceOutline.ts']) {
  const [w, s, e, n] = REGION
  const [x0, y0] = mercator([w, n])
  const [x1, y1] = mercator([e, s])
  const box = [x0, y0, x1, y1]
  const land = landPath(JSON.parse(readFileSync(landFile, 'utf8')).features, box)
  const borders = bordersPath(JSON.parse(readFileSync(bordersFile, 'utf8')).features, box)
  writeFileSync(
    outFile,
    `// Generated by scripts/france-outline.mjs: do not edit by hand.
// Natural Earth 1:10m land and land borders (public domain, naturalearthdata.com),
// clipped to REGION (lon/lat), in Web Mercator on a world WORLD units wide, y down.
export const WORLD = ${WORLD}
export const REGION = [${REGION.join(', ')}] as const
export const LAND =
  '${land}'
export const BORDERS =
  '${borders}'
`,
  )
  console.log(`${outFile}: land ${land.length} chars, borders ${borders.length} chars`)
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  main(process.argv.slice(2))
