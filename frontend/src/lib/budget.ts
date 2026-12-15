/**
 * The reader's loan settings for the « Budget » of an ad: down payment,
 * duration, rate. Kept in the browser, like the theme: the account stores no
 * financial profile, and the same settings should hold from one ad to the next.
 * `null` leaves a setting to the server's default (a tenth of the price, 25
 * years, the indicative rate).
 */
export interface BudgetSettings {
  downPayment: number | null
  years: number | null
  ratePct: number | null
}

const KEY = 'arpent.budget'

/** The durations offered: the ones the server has an indicative rate for. */
export const DURATIONS = [10, 15, 20, 25]
/** What the server accepts: beyond, it answers 422. */
export const MAX_DOWN_PAYMENT = 1_000_000_000
export const MAX_RATE = 15

export function validDownPayment(v: unknown): v is number {
  return typeof v === 'number' && v >= 0 && v <= MAX_DOWN_PAYMENT
}

export function validRate(v: unknown): v is number {
  return typeof v === 'number' && v >= 0 && v <= MAX_RATE
}

/** The stored settings; anything missing, unreadable or out of range is `null`. */
export function readBudget(storage: Pick<Storage, 'getItem'> = localStorage): BudgetSettings {
  let kept: Partial<Record<keyof BudgetSettings, unknown>> | null = null
  try {
    // Stryker disable next-line StringLiteral: no text at all is not JSON either, and ends in the same catch
    kept = JSON.parse(storage.getItem(KEY) ?? 'null')
  } catch {
    // Storage blocked or not JSON: the defaults.
  }
  return {
    downPayment: validDownPayment(kept?.downPayment) ? kept.downPayment : null,
    years: DURATIONS.find((d) => d === kept?.years) ?? null,
    ratePct: validRate(kept?.ratePct) ? kept.ratePct : null,
  }
}

export function writeBudget(
  settings: BudgetSettings,
  storage: Pick<Storage, 'setItem'> = localStorage,
): void {
  try {
    storage.setItem(KEY, JSON.stringify(settings))
  } catch {
    // Full or blocked: the settings hold for this page, only not kept.
  }
}
