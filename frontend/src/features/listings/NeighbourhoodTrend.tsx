import { useId } from 'react'
import type { PriceTrend } from '../../api/client'
import { formatValue, niceTicks } from '../chat/chartScale'

const n = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })

// What the sales are, in the plural: a plot's `scope` says which plots.
const SCOPES: Record<string, string> = {
  'terrain à bâtir': 'terrains à bâtir',
  'terrain nu, tous usages': 'terrains nus, tous usages',
}
const KINDS: Record<string, string> = {
  apartment: 'appartements',
  house: 'maisons',
  parking: 'dépendances (garages, parkings)',
}

// Under 3 % either way over the whole period, the median of a few dozen sales
// a year has not moved: it reads « stable », not « +1 % ».
const STABLE_PCT = 3
// Year labels the axis has room for on a phone; past that, every other one.
const MAX_LABELS = 7

type Year = PriceTrend['years'][number]
type Known = Year & { median: number }

/**
 * « Tendance du quartier » — the yearly median of the DVF sales like this ad
 * around it: a curve with the ad's own level across it, the change over the
 * period in a line, and every year's figures in a table. A year with too few
 * sales breaks the curve and keeps its count: the gap is the data.
 */
export function NeighbourhoodTrend({ trend }: { trend: PriceTrend }) {
  const titleId = useId()
  const years = trend.years
  const known = years.filter((y): y is Known => y.median != null)
  const first = known[0]!
  const last = known[known.length - 1]!
  const own = trend.listing_value ?? null
  const value = (v: number) => `${n.format(v)} ${trend.unit}`

  const levels = known.map((y) => y.median)
  const ticks = niceTicks(Math.min(...levels, own ?? Infinity), Math.max(...levels, own ?? 0))
  const lo = ticks[0]!
  const span = ticks[ticks.length - 1]! - lo
  // In percent of the plot, to the hundredth: no float noise in the markup.
  const xAt = (i: number) => Math.round((i / (years.length - 1)) * 1e4) / 100
  const yAt = (v: number) => Math.round((1 - (v - lo) / span) * 1e4) / 100

  const pct = Math.round(trend.change_pct)
  const stable = Math.abs(pct) < STABLE_PCT
  const sign = Math.sign(pct) === 1 ? '+' : '−'
  const period = `${trend.to_year - trend.from_year} ans`
  const every = Math.ceil(years.length / MAX_LABELS)

  return (
    <figure aria-labelledby={titleId} className="flex flex-col gap-2">
      <figcaption>
        <h3 id={titleId} className="text-sm font-medium">
          Tendance du quartier
        </h3>
        <p className="text-sm text-muted">
          Médiane annuelle des ventes (DVF), en {trend.unit} : {population(trend)}, à moins de{' '}
          {n.format(trend.radius_m / 1000)} km de l’annonce.
        </p>
      </figcaption>
      <p className="text-sm text-muted">
        <span className="font-medium text-fg">
          {stable ? `Stable sur ${period}` : `${sign}${Math.abs(pct)} % en ${period}`}
        </span>{' '}
        · de {n.format(first.median)} à {value(last.median)} entre {trend.from_year} et{' '}
        {trend.to_year}
      </p>
      <div className="grid items-start gap-4 @3xl:grid-cols-[minmax(0,1fr)_auto]">
        <div
          role="img"
          aria-label={
            `Médiane des ventes par année, de ${value(first.median)} en ${first.year} à ` +
            `${value(last.median)} en ${last.year}` +
            (own != null ? `. Ce bien : ${value(own)}.` : '.')
          }
          className="pt-5 pr-4 pb-6 pl-12 text-xs"
        >
          <div className="relative h-40">
            {ticks.map((t) => (
              <span
                key={t}
                className="absolute inset-x-0 border-t border-line"
                style={{ top: `${yAt(t)}%` }}
              >
                <span className="absolute right-full -translate-y-1/2 pr-2 text-muted tabular-nums">
                  {formatValue(t)}
                </span>
              </span>
            ))}
            <svg
              viewBox="0 0 100 100"
              preserveAspectRatio="none"
              aria-hidden
              className="absolute inset-0 size-full overflow-visible"
            >
              {runs(years).map((run) => (
                <path
                  key={run[0]}
                  d={`M${run.map((i) => `${xAt(i)},${yAt(years[i]!.median!)}`).join('L')}`}
                  fill="none"
                  strokeWidth={2}
                  strokeLinejoin="round"
                  vectorEffect="non-scaling-stroke"
                  className="stroke-(--series-2)"
                />
              ))}
            </svg>
            {own != null && (
              <span
                className="absolute inset-x-0 border-t border-dashed border-accent"
                style={{ top: `${yAt(own)}%` }}
              >
                <span className="absolute bottom-0 left-0 font-medium whitespace-nowrap text-accent-fg">
                  Ce bien {value(own)}
                </span>
              </span>
            )}
            {years.map((y, i) => (
              <span key={y.year} className="absolute inset-y-0" style={{ left: `${xAt(i)}%` }}>
                {y.median != null && (
                  <span
                    className="absolute -ml-1 -mt-1 size-2 rounded-full bg-(--series-2)"
                    style={{ top: `${yAt(y.median)}%` }}
                  />
                )}
                {(years.length - 1 - i) % every === 0 && (
                  <span className="absolute top-full -translate-x-1/2 pt-1.5 text-muted">
                    {y.year}
                  </span>
                )}
              </span>
            ))}
          </div>
        </div>
        <table className="text-sm whitespace-nowrap [&_td]:px-3 [&_td]:py-1 [&_th]:px-3 [&_th]:py-1 [&_tr]:border-t [&_tr]:border-line">
          <caption className="sr-only">Prix médian et ventes par année</caption>
          <thead className="text-xs text-muted">
            <tr>
              <th scope="col" className="text-left font-normal">
                Année
              </th>
              <th scope="col" className="text-right font-normal">
                Médiane
              </th>
              <th scope="col" className="text-right font-normal">
                Ventes
              </th>
            </tr>
          </thead>
          <tbody>
            {years.map((y) => (
              <tr key={y.year}>
                <th scope="row" className="text-left font-normal">
                  {y.year}
                </th>
                <td className="text-right font-medium tabular-nums">
                  {y.median != null ? value(y.median) : '—'}
                </td>
                <td className="text-right text-muted tabular-nums">{n.format(y.n)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted">
        Source : DVF, ventes notariées. Pas de médiane pour une année de moins de {trend.min_sales}{' '}
        ventes.
      </p>
    </figure>
  )
}

/** « appartements de 47 à 109 m² », « maisons », « terrains à bâtir de 420 à 980 m² ». */
function population(trend: PriceTrend): string {
  const kind =
    (trend.scope && SCOPES[trend.scope]) ||
    (trend.property_type && KINDS[trend.property_type]) ||
    'logements de tout type'
  const band = trend.surface_band
  return band ? `${kind} de ${n.format(band[0]!)} à ${n.format(band[1]!)} m²` : kind
}

/** The years that hold a median, by index, cut wherever one does not. */
function runs(years: Year[]): number[][] {
  const out: number[][] = []
  years.forEach((y, i) => {
    if (y.median == null) return
    if (i > 0 && years[i - 1]!.median != null) out[out.length - 1]!.push(i)
    else out.push([i])
  })
  return out
}
