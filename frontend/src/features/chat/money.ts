/** Amounts as the cash-flow card writes them (`CashflowBlockView`). */
const NUMBER = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })
export const PCT = new Intl.NumberFormat('fr-FR', {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
})

/** « 1 274 € », with a true minus sign. */
export function eur(v: number): string {
  return `${v < 0 ? '−' : ''}${NUMBER.format(Math.abs(v))}\u00a0€`
}

/** « +106 € » / « −29 € » : a cash-flow is read by its sign first. */
export function signed(v: number): string {
  return `${v > 0 ? '+' : ''}${eur(v)}`
}

/** A gain in green, a loss in red; nothing left is no loss. */
export function tone(v: number): string {
  return v < 0 ? 'text-danger-fg' : 'text-success-fg'
}

/** A loan rate: « 3,45 % », « 3,5 % ». */
export const RATE = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 })
