import type { ReactNode } from 'react'
import { useLiving, type Living } from '../../api/map'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { FoldedCaveats } from './LegendRents'
import { figure, hospital, rankOf } from './living'

/**
 * « Cadre de vie » of a clicked commune: its score and its rank among the
 * communes of its size, what the score is made of, then the figures one asks
 * first — burglaries, emergency department. The rankings of mafrance.app stand
 * apart, under that site's name.
 */
export function LivingBlock({ insee }: { insee: string }) {
  const { data, isPending } = useLiving(insee)
  return (
    <section aria-label="Cadre de vie" className="mt-3 border-t border-line pt-3 text-sm">
      <h3 className="text-[11px] font-semibold tracking-wider text-muted uppercase">
        Cadre de vie
      </h3>
      {isPending ? (
        <SkeletonGroup label="Chargement du cadre de vie…" className="mt-2 space-y-2">
          <Skeleton className="h-5 w-2/3" />
          <Skeleton className="h-16 w-full" />
        </SkeletonGroup>
      ) : data ? (
        <Figures living={data} />
      ) : (
        <p className="mt-1 text-muted">Indisponible pour cette commune.</p>
      )}
    </section>
  )
}

function Figures({ living }: { living: Living }) {
  const { safety, health, mafrance } = living
  const burglary = safety.indicators.find((i) => i.key === 'burglary')
  return (
    <>
      {living.score != null ? (
        <>
          <p className="mt-1">
            <span className="text-base font-semibold tabular-nums">{living.score}/100</span>
            {living.rank != null && living.rank_of != null && (
              <span className="tabular-nums"> · {rankOf(living.rank, living.rank_of)}</span>
            )}
          </p>
          <p className="text-[11px] text-muted">parmi les {living.peers}, selon Arpent</p>
          <ul aria-label="Détail du score" className="mt-2 space-y-1">
            {living.criteria.map((c) => (
              <li key={c.key} className="flex items-center gap-2 text-xs">
                <span className="w-36 shrink-0 text-muted">{c.label}</span>
                <span aria-hidden className="h-1.5 flex-1 rounded-full bg-panel-hover">
                  <span
                    className="block h-full rounded-full bg-accent-strong"
                    style={{ width: `${c.score}%` }}
                  />
                </span>
                <span className="w-7 text-right tabular-nums">{c.score}</span>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="mt-1 text-xs text-muted">Pas de classement : {living.unranked}.</p>
      )}
      <dl className="mt-2 space-y-1 text-xs">
        {burglary?.rate != null && (
          <Line label="Cambriolages">
            {burglary.published ? '' : '≈ '}
            {figure(burglary.rate)} {burglary.unit}
            {burglary.peers_rate != null && (
              <span className="text-muted"> (comparables : {figure(burglary.peers_rate)})</span>
            )}
          </Line>
        )}
        <Line label="Urgences">{hospital(health.emergency)}</Line>
        {mafrance && (
          <Line
            label={
              <a href={mafrance.url} target="_blank" rel="noreferrer" className="underline">
                {mafrance.source}
              </a>
            }
          >
            {mafrance.rankings.map((r) => (
              <span key={r.key} className="block">
                {r.label} : {rankOf(r.rank, r.rank_of)}
              </span>
            ))}
          </Line>
        )}
      </dl>
      <FoldedCaveats
        summary="Comment lire ces chiffres"
        lines={[...living.caveats, ...safety.caveats, ...(mafrance?.caveats ?? [])]}
      />
    </>
  )
}

function Line({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex gap-2">
      <dt className="w-24 shrink-0 text-muted">{label}</dt>
      <dd className="min-w-0 flex-1">{children}</dd>
    </div>
  )
}
