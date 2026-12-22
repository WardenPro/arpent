import type { MapKind } from '../../../api/map'
import { formatPpsqm } from '../../../lib/format'
import { furnishedLabel } from '../../../lib/furnished'
import { LegendRents } from '../../map/LegendRents'
import { legendClasses } from '../../map/palette'
import type { Choropleth } from './choropleth'

const count = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })
const plural = (n: number, [one, many]: [string, string]) =>
  `${count.format(n)} ${n > 1 ? many : one}`

function range(from: number | null, to: number | null, kind?: MapKind): string {
  const format = (n: number) => formatPpsqm(n, kind)
  if (from == null && to == null) return 'Un seul prix dans la zone'
  if (from == null) return `moins de ${format(to!)}`
  if (to == null) return `${format(from)} et plus`
  return `${kind === 'for_rent' ? from.toLocaleString('fr-FR') : count.format(from)} à ${format(to)}`
}

/** Nothing loaded: no figure either, so no class. */
// Stryker disable next-line ArrayDeclaration: without data there is no zone, so no class is drawn
const NO_BREAKS: number[] = []

type Props = { kind?: MapKind; data?: Choropleth; loading: boolean; error: boolean }

/**
 * « PRIX DE VENTE (€/M², VENTES) · PAR COMMUNE » (or « PAR SECTION », zoomed
 * in): the colour ramp of the choropleth with its cut points under the
 * joins, and the figures of the zone shown. The ranges are a list for screen
 * readers; the bar is decoration.
 */
export function PriceRamp({ data, loading, error, kind }: Props) {
  const rental = kind === 'for_rent'
  const zone = data?.zone
  const state = rental ? furnishedLabel(data?.furnished)?.toLowerCase() : undefined
  const reference = rental ? data?.reference : undefined
  const figure = reference ? zone?.referencePpsqm : zone?.medianPpsqm
  const classes = legendClasses(data?.breaks ?? NO_BREAKS, figure != null)
  const priced = !!zone && classes.length > 0 && !error && !data!.tooWide
  return (
    <section
      aria-label="Légende des prix"
      aria-busy={loading}
      className="w-72 max-w-full rounded-xl border border-line bg-bg/95 p-3 text-xs shadow-lg backdrop-blur"
    >
      <h2 className="font-semibold tracking-wide text-muted uppercase">
        {reference
          ? 'Loyers estimés (€/m²/mois)'
          : rental
            ? 'Loyers demandés (€/m²/mois)'
            : 'Prix de vente (€/m², ventes)'}{' '}
        · {state && `${state} · `}
        {data ? `par ${data.unit[0]}` : 'zone affichée'}
      </h2>
      {error ? (
        <p className="mt-2">Données de prix indisponibles.</p>
      ) : data?.tooWide ? (
        <p className="mt-2">Zoomez sur une région pour afficher les prix.</p>
      ) : priced ? (
        <>
          <div aria-hidden="true" className="mt-2 flex h-2.5 overflow-hidden rounded-full">
            {classes.map((c) => (
              <span key={c.color} className="flex-1" style={{ background: c.color }} />
            ))}
          </div>
          <div aria-hidden="true" className="relative mt-1 h-4 text-[11px] text-muted">
            {data.breaks.map((b, i) => (
              <span
                key={b}
                className="absolute -translate-x-1/2 tabular-nums"
                style={{ left: `${((i + 1) / classes.length) * 100}%` }}
              >
                {rental ? b.toLocaleString('fr-FR') : count.format(b)}
              </span>
            ))}
          </div>
          <ul className="sr-only">
            {classes.map((c) => (
              <li key={c.color}>{range(c.from, c.to, kind)}</li>
            ))}
          </ul>
          <p className="mt-1">
            <strong className="text-sm">{formatPpsqm(figure, kind) ?? '—'}</strong>{' '}
            <span className="text-muted">
              ·{' '}
              {!reference &&
                `${
                  rental
                    ? plural(zone.rents ?? 0, ['loyer', 'loyers'])
                    : plural(zone.sales, ['vente', 'ventes'])
                } · `}
              {plural(zone.units, data.unit)}
            </span>
          </p>
        </>
      ) : loading ? (
        <p className="mt-2 text-muted">Chargement des prix…</p>
      ) : (
        <p className="mt-2 text-muted">
          {rental ? 'Aucun loyer exploitable dans la zone.' : 'Aucune vente dans la zone.'}
        </p>
      )}
      {rental && (
        <LegendRents
          reference={priced ? reference : undefined}
          zone={priced ? { median_ppsqm: zone.medianPpsqm, rents: zone.rents } : undefined}
          split={priced ? zone.byFurnishing : null}
          caveats={data?.caveats}
        />
      )}
    </section>
  )
}
