import type { CommunesMap, MapListings } from '../../api/client'
import type { MapKind } from '../../api/map'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { formatPpsqm } from '../../lib/format'
import { furnishedLabel } from '../../lib/furnished'
import { useNarrowScreen } from '../../lib/screen'
import { LegendRents } from './LegendRents'
import { legendClasses } from './palette'

const count = new Intl.NumberFormat('fr-FR')
const short = (v: number) => count.format(Math.round(v))

/** `bare`: without the unit, which the title has.
 * `single`: the one class there is when a single unit (commune, département) is priced. */
function range(
  from: number | null,
  to: number | null,
  single: string,
  rental: boolean,
  bare: boolean,
): string {
  const amount = (v: number) => (rental ? count.format(v) : short(v))
  const unit = bare ? '' : rental ? ' €/m²/mois' : ' €/m²'
  if (from == null && to == null) return single
  if (from == null) return `< ${amount(to!)}${unit}`
  if (to == null) return `≥ ${amount(from)}${unit}`
  return `${amount(from)} – ${amount(to)}${unit}`
}

const plural = (n: number, word: string) => `${count.format(n)} ${word}${n > 1 ? 's' : ''}`

// Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
const NO_CLASS = ''

type Props = { kind?: MapKind; data?: CommunesMap; pins?: MapListings; loading: boolean }

/**
 * « PRIX DE VENTE (€/M², VENTES) · ZONE AFFICHÉE », the zone's totals and the
 * six classes. Zoomed out past a region, the same for the overview's
 * départements, and how to get down to their communes.
 */
export function Legend({ data, pins, loading, kind }: Props) {
  const rental = kind === 'for_rent'
  const zone = data?.zone
  const state = rental ? furnishedLabel(data?.furnished)?.toLowerCase() : undefined
  // Rentals: the national estimates the map is coloured with, else our ads alone.
  const reference = rental ? data?.reference : null
  const figure = reference ? zone?.reference_ppsqm : zone?.median_ppsqm
  // More than three classes over a phone's map: two columns, three rows.
  const tight = useNarrowScreen() && !!reference && data!.breaks.length > 2
  const overview = data?.too_wide === true
  const priced = !!zone && (overview ? zone.departments : zone.communes) > 0
  return (
    <section
      aria-label="Légende"
      aria-busy={loading}
      className="mosaic-warm w-72 max-w-full rounded-2xl border border-line p-3 md:w-80 md:p-5 text-xs shadow-lg backdrop-blur"
    >
      <h2 className="font-semibold tracking-wide text-muted uppercase">
        {reference
          ? 'Loyers estimés (€/m²/mois)'
          : rental
            ? 'Loyers demandés (€/m²/mois)'
            : 'Prix de vente (€/m², ventes)'}
        {state && ` · ${state}`} · zone affichée
      </h2>
      {priced ? (
        <>
          <p className="mt-2 text-sm">
            <strong className="text-base">{formatPpsqm(figure, kind) ?? '—'}</strong>{' '}
            <span className="text-muted">
              ·{' '}
              {!reference &&
                `${rental ? plural(zone.rents ?? 0, 'loyer') : plural(zone.sales, 'vente')} · `}
              {overview
                ? plural(zone.departments, 'département')
                : plural(zone.communes, 'commune')}
              {/* Beside an estimate, the ads are counted with our own rents below. */}
              {!reference && ` · ${plural(zone.ads, 'annonce')}`}
            </span>
          </p>
          <ul className={`mt-2 grid gap-1 ${tight ? 'grid-flow-col grid-rows-3' : NO_CLASS}`}>
            {legendClasses(data.breaks, figure != null).map((c) => (
              <li key={c.color} className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="h-3 w-6 rounded-sm"
                  style={{ background: c.color }}
                />
                {range(
                  c.from,
                  c.to,
                  overview ? 'Un seul département avec un prix' : 'Une seule commune avec un prix',
                  rental,
                  tight,
                )}
              </li>
            ))}
          </ul>
        </>
      ) : loading ? (
        <LegendSkeleton />
      ) : rental ? (
        <p className="mt-2 text-muted">Aucun loyer exploitable dans la zone.</p>
      ) : (
        !overview && <p className="mt-2 text-muted">Aucune vente dans la zone.</p>
      )}
      {rental && (
        <LegendRents
          reference={reference}
          zone={priced ? zone : undefined}
          online={priced ? zone.ads : undefined}
          split={priced ? zone.by_furnishing : null}
          caveats={data?.caveats}
        />
      )}
      {overview && (
        <p className="mt-2">
          Vue par département. Cliquez sur un département, ou zoomez, pour les{' '}
          {rental ? 'loyers' : 'prix'} par commune.
        </p>
      )}
      {pins && (
        <p className="mt-2 text-muted">
          {pins.truncated
            ? `Les ${count.format(pins.listings.length)} annonces les plus récentes sur ${count.format(pins.total)} sont épinglées : zoomez pour voir les autres.`
            : `${plural(pins.total, 'annonce')} sur la carte, une épingle chacune.`}
        </p>
      )}
      {data?.truncated && (
        <p className="mt-2 text-muted">
          Zone dense : seules les mailles les plus actives sont tracées.
        </p>
      )}
    </section>
  )
}

/** Where the figures will be: the colour bar, then two short lines of text. */
function LegendSkeleton() {
  return (
    <SkeletonGroup label="Chargement de la légende" className="mt-2 space-y-2">
      <Skeleton className="h-3 w-full bg-linear-to-r from-panel-hover via-line to-panel-hover" />
      <Skeleton className="h-3 w-1/2" />
      <Skeleton className="h-3 w-1/3" />
    </SkeletonGroup>
  )
}
