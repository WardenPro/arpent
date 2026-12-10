const NUMBER = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })
const SMALL = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })

export function formatValue(v: number, unit = ''): string {
  const text = (Math.abs(v) < 100 ? SMALL : NUMBER).format(v)
  return unit ? `${text} ${unit}` : text
}

/** Three to five round steps covering [lo, hi]. */
export function niceTicks(lo: number, hi: number): number[] {
  if (lo === hi) {
    const pad = Math.abs(lo) * 0.05 || 1
    lo -= pad
    hi += pad
  }
  const raw = (hi - lo) / 4
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag
  const out: number[] = []
  for (let t = Math.floor(lo / step) * step; t <= hi + step * 1e-9; t += step) out.push(t)
  if (out[out.length - 1]! < hi) out.push(out[out.length - 1]! + step)
  return out
}
