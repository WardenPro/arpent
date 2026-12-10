import type { CommunesMap, MapListings } from '../../api/client'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { formatPpsqm } from '../../lib/format'
import { legendClasses } from './palette'

const count = new Intl.NumberFormat('fr-FR')
const short = (v: number) => count.format(Math.round(v))

function range(from: number | null, to: number | null): string {
  if (from == null && to == null) return 'Une seule commune avec un prix'
  if (from == null) return `< ${short(to!)} €/m²`
  if (to == null) return `≥ ${short(from)} €/m²`
  return `${short(from)} – ${short(to)} €/m²`
}

const plural = (n: number, word: string) => `${count.format(n)} ${word}${n > 1 ? 's' : ''}`

type Props = { data?: CommunesMap; pins?: MapListings; loading: boolean }

/** « PRIX DE VENTE (€/M², VENTES) · ZONE AFFICHÉE », the zone's totals and the six classes. */
export function Legend({ data, pins, loading }: Props) {
  const zone = data?.zone
  return (
    <section
      aria-label="Légende"
      aria-busy={loading}
      className="w-72 max-w-full rounded-xl border border-line bg-bg/95 p-3 text-xs shadow-lg backdrop-blur"
    >
      <h2 className="font-semibold tracking-wide text-muted uppercase">
        Prix de vente (€/m², ventes) · zone affichée
      </h2>
      {data?.too_wide ? (
        <p className="mt-2">Zoomez sur une région pour afficher les prix par commune.</p>
      ) : zone && zone.communes > 0 ? (
        <>
          <p className="mt-2 text-sm">
            <strong className="text-base">{formatPpsqm(zone.median_ppsqm) ?? '—'}</strong>{' '}
            <span className="text-muted">
              · {plural(zone.sales, 'vente')} · {plural(zone.communes, 'commune')} ·{' '}
              {plural(zone.ads, 'annonce')}
            </span>
          </p>
          <ul className="mt-2 grid gap-1">
            {legendClasses(data.breaks, zone.median_ppsqm != null).map((c) => (
              <li key={c.color} className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="h-3 w-6 rounded-sm"
                  style={{ background: c.color }}
                />
                {range(c.from, c.to)}
              </li>
            ))}
          </ul>
        </>
      ) : loading ? (
        <LegendSkeleton />
      ) : (
        <p className="mt-2 text-muted">Aucune vente dans la zone.</p>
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
