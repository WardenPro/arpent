export interface Period<T> {
  label: string
  items: T[]
}

const LABELS = ['Aujourd’hui', 'Hier', '7 derniers jours', 'Plus anciennes'] as const

/** Local midnight, `back` days before the day of `now`. */
function midnight(now: Date, back: number): number {
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() - back).getTime() / 1000
}

/**
 * Items by when they last moved, by calendar day: « Aujourd’hui », « Hier »,
 * « 7 derniers jours », « Plus anciennes ». The order of the items is kept and
 * an empty period is left out.
 */
export function byPeriod<T extends { updated_at: number }>(
  items: T[],
  now = new Date(),
): Period<T>[] {
  const starts = [midnight(now, 0), midnight(now, 1), midnight(now, 7), -Infinity]
  const periods = LABELS.map((label): Period<T> => ({ label, items: [] }))
  for (const item of items) {
    // Stryker disable next-line OptionalChaining: the last period starts at -Infinity, so one always matches
    periods[starts.findIndex((start) => item.updated_at >= start)]?.items.push(item)
  }
  return periods.filter((p) => p.items.length > 0)
}
