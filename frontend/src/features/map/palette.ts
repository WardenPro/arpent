import type { ExpressionSpecification } from '@maplibre/maplibre-gl-style-spec'

/** The legacy map's six classes, cool to hot (arpent/web/static/map.js). */
export const PALETTE = ['#0f5c66', '#2a9d8f', '#95cf5f', '#f4d150', '#f0913f', '#df3f2b']
export const MISSING = '#9ca3af'

/** From this zoom a cell is painted with its own median, not its commune's. */
export const STREET_ZOOM = 13

export type LegendClass = { color: string; from: number | null; to: number | null }

/**
 * One entry per colour actually used: `breaks` has at most five cut points,
 * and none when the zone has a single priced commune — painted in the first colour.
 */
export function legendClasses(breaks: number[], priced = true): LegendClass[] {
  if (!breaks.length) return priced ? [{ color: PALETTE[0]!, from: null, to: null }] : []
  return [null, ...breaks].map((from, i) => ({
    color: PALETTE[Math.min(i, PALETTE.length - 1)]!,
    from,
    to: breaks[i] ?? null,
  }))
}

export function stepOn(prop: 'value' | 'cell_value', breaks: number[]): ExpressionSpecification {
  const value: ExpressionSpecification = ['to-number', ['get', prop]]
  const classes: (number | string)[] = [PALETTE[0]!]
  breaks.forEach((b, i) => classes.push(b, PALETTE[Math.min(i + 1, PALETTE.length - 1)]!))
  // No cut point (a single priced commune): every cell takes the first colour.
  const coloured =
    breaks.length > 0
      ? (['step', value, ...classes] as unknown as ExpressionSpecification)
      : PALETTE[0]!
  return ['case', ['==', ['get', prop], null], MISSING, coloured]
}

/**
 * Commune colour while zoomed out, the cell's own colour at street level.
 * maplibre only accepts `zoom` at the top of a paint expression, hence the
 * outer step on zoom rather than a `case`.
 */
export function fillColor(breaks: number[]): ExpressionSpecification {
  return [
    'step',
    ['zoom'],
    stepOn('value', breaks),
    STREET_ZOOM,
    stepOn('cell_value', breaks),
  ] as unknown as ExpressionSpecification
}
