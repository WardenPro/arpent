import { CircleAlert, CircleCheck, CircleDashed } from 'lucide-react'
import type { ReactNode } from 'react'
import { useSaveSearch, useSearches } from '../../api/account'
import type { Coverage } from '../../api/map'
import { formatCount } from '../../lib/format'
import { FoldedCaveats } from '../map/LegendRents'
import { cityName } from '../map/links'
import { ago, delay, followQuery, follows, fullReadLine, missingLines, STATUS } from './wording'

const ICONS = { followed: CircleCheck, partial: CircleAlert, none: CircleDashed }
// Stryker disable next-line ObjectLiteral,StringLiteral: the colour only, the words beside it say the verdict
const TONES = { followed: 'text-success-fg', partial: 'text-accent-fg', none: 'text-muted' }

/** The verdict, in words beside its icon: the colour alone never says it. */
export function CoverageStatus({ status }: { status: Coverage['status'] }) {
  const Icon = ICONS[status]
  return (
    <span className="inline-flex items-center gap-1.5 font-medium">
      <Icon
        size={16}
        aria-hidden
        // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
        className={`shrink-0 ${TONES[status]}`}
      />
      {STATUS[status]}
    </span>
  )
}

/** What the verdict rests on: readings, delay and what prices are compared with. */
export function CoverageFacts({ coverage: c }: { coverage: Coverage }) {
  const renting = c.kind === 'for_rent'
  return (
    <>
      {missingLines(c).map((line) => (
        <p key={line} className="mt-1 text-xs text-muted">
          {line}
        </p>
      ))}
      <dl className="mt-2 space-y-1 text-xs">
        <Line label="Dernière lecture">{c.read_at ? ago(c.read_at) : 'jamais'}</Line>
        <Line label="Lue en entier">
          {c.full_read ? fullReadLine(c.full_read) : 'pas encore'}
        </Line>
        <Line label="Annonces suivies">
          {c.sources.length
            ? c.sources.map((s) => `${s.label} ${s.ads}`).join(' · ')
            : 'aucune en ligne'}
          {c.new_ads > 0 && `, dont ${formatCount(c.new_ads, 'nouvelle', 'nouvelles')} en 7 jours`}
        </Line>
        {c.delay_hours != null && (
          <Line label="Délai habituel">
            {delay(c.delay_hours)} entre la mise en ligne et la lecture
          </Line>
        )}
        <Line label="Comparables">
          {renting
            ? `${formatCount(c.comparables, 'loyer relevé', 'loyers relevés')} depuis un an`
            : formatCount(c.comparables, 'vente notariée (DVF)', 'ventes notariées (DVF)')}
        </Line>
      </dl>
      <FoldedCaveats summary="Ce que ce suivi ne voit pas" lines={c.caveats} />
    </>
  )
}

function Line({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex gap-2">
      <dt className="w-28 shrink-0 text-muted">{label}</dt>
      <dd className="min-w-0 flex-1">{children}</dd>
    </div>
  )
}

/**
 * « Suivre cette ville »: saves the search of all its ads with the new-ads
 * alert, which is also what has the worker read the town (worker/prices.py).
 * Not offered where the town is followed already, by Arpent or by the person.
 */
export function FollowCity({ coverage: c }: { coverage: Coverage }) {
  const searches = useSearches()
  const save = useSaveSearch()
  const city = cityName(c.name)
  if (!searches.data) return null
  if (searches.data.some((s) => follows(s, c.name, c.kind)))
    return (
      <p className="mt-2 text-xs text-muted">
        Vous suivez cette ville : une notification à chaque nouvelle annonce lue.
      </p>
    )
  if (c.status === 'followed') return null
  return (
    <div className="mt-2">
      <button
        type="button"
        disabled={save.isPending}
        onClick={() =>
          save.mutate({
            name: `${c.kind === 'for_rent' ? 'Locations' : 'Ventes'} à ${city}`,
            query: followQuery(c.name, c.kind),
            watch: false,
            alert_new: true,
            alert_price_drop: false,
            alert_email: false,
            watch_every_h: 24,
          })
        }
        className="rounded-md border border-line px-3 py-1.5 text-sm font-medium hover:bg-panel-hover disabled:opacity-60"
      >
        Suivre cette ville
      </button>
      <p className="mt-1 text-[11px] text-muted">
        {c.daily_reading
          ? 'Arpent lira chaque jour ses annonces les plus récentes et vous préviendra des nouvelles.'
          : 'Vous recevrez une notification quand Arpent y lira une nouvelle annonce.'}
      </p>
      {save.isError && (
        <p role="alert" className="mt-1 text-xs text-accent-fg">
          {save.error.message}
        </p>
      )}
    </div>
  )
}
