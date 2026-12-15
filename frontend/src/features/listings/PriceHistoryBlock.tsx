import type { ListingDetail } from '../../api/client'
import { formatCount, formatPrice } from '../../lib/format'

type Level = ListingDetail['price_history'][number]

const DAY = 86_400
// The reader's calendar, wherever the page is rendered.
const date = new Intl.DateTimeFormat('fr-FR', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'Europe/Paris',
})
const pct = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })

const on = (seconds: number): string => date.format(seconds * 1000)
const days = (from: number, to: number): number => Math.round((to - from) / DAY)
const span = (n: number): string => formatCount(n, 'jour', 'jours')

/** A drop from a level to the next: two in a row never have the same price (see the block). */
const fell = (from: Level, to: Level): boolean => Math.sign(from.price - to.price) === 1

/** « −3,9 % », « +2 % », « 0 % »: a price against an earlier one. */
function change(from: number, to: number): string {
  const moved = (to / from - 1) * 100
  return `${['−', '', '+'][Math.sign(moved) + 1]!}${pct.format(Math.abs(moved))} %`
}

/**
 * « Historique du prix » — the asking prices the ad went through since we
 * first saw it: a line of synthesis, the curve, and every level in figures.
 * A price that never moved is said in one line (it is an answer, and a curve
 * of one point shows nothing); an ad never priced has no block.
 */
export function PriceHistoryBlock({ detail }: { detail: ListingDetail }) {
  // Stryker disable next-line ArrayDeclaration: a stand-in entry has no price, and the filter below drops it
  const seen = detail.price_history ?? []
  // A level at the price of the one before it is the same price, seen again.
  const levels = seen.filter((l, i) => l.price !== seen[i - 1]?.price)
  if (levels.length === 0) return null
  const first = levels[0]!
  const last = levels[levels.length - 1]!
  // The last time the current price was seen: where what we know stops.
  const latest = seen[seen.length - 1]!
  const end = latest.last_observed_at ?? latest.observed_at
  const kind = detail.listing.kind
  const price = (level: Level): string => formatPrice(level.price, kind)
  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-lg font-semibold">Historique du prix</h2>
      {levels.length === 1 ? (
        <p className="text-sm text-muted">
          Prix inchangé depuis la première observation, le {on(first.observed_at)} :{' '}
          <span className="font-medium text-fg">{price(first)}</span> sur{' '}
          {span(days(first.observed_at, end))}.
        </p>
      ) : (
        <>
          <p className="text-sm text-muted">
            {moves(levels)} en {span(days(first.observed_at, end))} :{' '}
            <span className="font-medium text-fg">{change(first.price, last.price)}</span> depuis la
            première observation. Dernier prix observé pendant {span(days(last.observed_at, end))}.
          </p>
          <Curve
            levels={levels}
            end={end}
            label={levels.map((l) => `${price(l)} le ${on(l.observed_at)}`)}
          />
          <ol className="flex flex-col gap-1 text-sm">
            {levels.map((level, i) => {
              const before = levels[i - 1]
              const drop = before && fell(before, level)
              return (
                <li key={i} className="flex flex-wrap gap-x-4 tabular-nums">
                  <span className="w-28 text-muted">{on(level.observed_at)}</span>
                  <span className="font-medium">{price(level)}</span>
                  {before && (
                    <span className={drop ? 'text-success-fg' : 'text-accent-fg'}>
                      {change(before.price, level.price)}
                    </span>
                  )}
                </li>
              )
            })}
          </ol>
        </>
      )}
    </section>
  )
}

/** « 2 baisses », « 1 baisse et 1 hausse »: how the price moved, level to level. */
function moves(levels: Level[]): string {
  const drops = levels.filter((l, i) => i > 0 && fell(levels[i - 1]!, l)).length
  const raises = levels.length - 1 - drops
  return [
    drops > 0 && formatCount(drops, 'baisse', 'baisses'),
    raises > 0 && formatCount(raises, 'hausse', 'hausses'),
  ]
    .filter(Boolean)
    .join(' et ')
}

/**
 * The price over time, in steps: a price stands until the next one is seen.
 * Time runs left to right up to the last observation, the highest price sits
 * at the top. The figures are in the list beside it; this is their shape.
 */
function Curve({ levels, end, label }: { levels: Level[]; end: number; label: string[] }) {
  const start = levels[0]!.observed_at
  const prices = levels.map((l) => l.price)
  const top = Math.max(...prices)
  // Two levels seen in the same second and never since: no division by zero.
  const x = (t: number) => ((t - start) / (end - start || 1)) * 100
  // Two levels differ in price (see above): the range is never empty.
  const y = (p: number) => ((top - p) / (top - Math.min(...prices))) * 100
  const points = levels.flatMap((l, i) => {
    const next = levels[i + 1]
    return [
      `${x(l.observed_at)},${y(l.price)}`,
      `${next ? x(next.observed_at) : 100},${y(l.price)}`,
    ]
  })
  return (
    <div className="max-w-xl text-xs text-muted">
      <div
        role="img"
        aria-label={`Courbe du prix : ${label.join(', ')}`}
        className="relative m-2 h-24"
      >
        <svg
          aria-hidden
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
          className="absolute inset-0 size-full overflow-visible"
        >
          <polyline
            points={points.join(' ')}
            fill="none"
            strokeWidth={2}
            vectorEffect="non-scaling-stroke"
            className="stroke-accent"
          />
        </svg>
        {levels.map((l, i) => (
          <span
            key={i}
            className="absolute -mt-1.5 -ml-1.5 size-3 rounded-full border-2 border-bg bg-accent"
            style={{ left: `${x(l.observed_at)}%`, top: `${y(l.price)}%` }}
          />
        ))}
      </div>
      <p className="flex justify-between">
        <span>{on(start)}</span>
        <span>{on(end)}</span>
      </p>
    </div>
  )
}
