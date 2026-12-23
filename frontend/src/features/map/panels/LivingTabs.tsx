import type { ReactNode } from 'react'
import type { Zone } from '../../../api/map'
import { Caveats } from '../FurnishingSplit'
import { FoldedCaveats } from '../LegendRents'
import { figure, hospital, rankOf } from '../living'
import { Heading, ZoneDot, ZoneLine } from './ZoneLine'
import { sortCaveats } from './caveats'
import { count } from './format'

type Props = { zones: Zone[] }
type Row = { key: string; label: ReactNode; cell: (z: Zone) => ReactNode }

/** Figures of several zones, one column each: the zone is its colour, named for a reader. */
function ZoneTable({ caption, zones, rows }: Props & { caption: string; rows: Row[] }) {
  return (
    <table className="mt-3 w-full text-xs">
      <caption className="mb-1 text-left text-[11px] text-muted">{caption}</caption>
      <thead>
        <tr>
          <td />
          {zones.map((z, i) => (
            <th key={z.code} scope="col" className="w-16 pb-1">
              <span className="flex justify-end">
                <ZoneDot index={i} />
              </span>
              <span className="sr-only">{z.label}</span>
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.key} className="border-t border-line align-top">
            <th scope="row" className="py-1 pr-2 text-left font-normal">
              {r.label}
            </th>
            {zones.map((z) => (
              <td key={z.code} className="py-1 text-right tabular-nums">
                {r.cell(z)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** The living conditions of the zones that have some. */
const knownOf = (zones: Zone[]) => zones.flatMap((z) => (z.living ? [z.living] : []))

const NO_FIGURE = 'pas de donnée pour cette commune'

/** « Cadre de vie »: each commune's score and rank, criterion by criterion, then mafrance.app's. */
export function LivingScores({ zones }: Props) {
  const known = knownOf(zones)
  // A village has no criterion: the rows are those of the first commune ranked.
  const criteria = known.find((l) => l.criteria.length > 0)?.criteria
  const other = known.find((l) => l.mafrance)?.mafrance
  const caveats = known.flatMap((l) => [...l.caveats, ...(l.mafrance?.caveats ?? [])])
  return (
    <>
      <Heading>Score d’Arpent sur 100 · rang parmi les communes de même taille</Heading>
      <ul className="space-y-2">
        {zones.map((z, i) => {
          const l = z.living
          return (
            <ZoneLine key={z.code} zone={z} index={i} tab="cadre_de_vie">
              {l?.score != null ? (
                <>
                  <span className="font-medium tabular-nums">{l.score}/100</span>{' '}
                  <span className="tabular-nums">· {rankOf(l.rank, l.rank_of)}</span>
                  <span className="block text-[11px] text-muted">{l.peers}</span>
                </>
              ) : (
                <span className="text-muted">
                  {l ? `pas de classement : ${l.unranked}` : NO_FIGURE}
                </span>
              )}
            </ZoneLine>
          )
        })}
      </ul>
      {criteria && (
        <ZoneTable
          caption="Ce qui fait le score, chaque critère sur 100"
          zones={zones}
          rows={criteria.map(({ key, label }) => ({
            key,
            label,
            cell: (z) => z.living?.criteria.find((c) => c.key === key)?.score ?? '—',
          }))}
        />
      )}
      {other && (
        <ZoneTable
          caption={`Selon ${other.source}, le 1er est le mieux classé`}
          zones={zones}
          rows={other.rankings.map(({ key, label }) => ({
            key,
            label,
            cell: (z) => {
              const r = z.living?.mafrance?.rankings.find((m) => m.key === key)
              return r ? rankOf(r.rank, r.rank_of) : '—'
            },
          }))}
        />
      )}
      <FoldedCaveats summary="Comment lire ces chiffres" lines={[...new Set(caveats)]} />
    </>
  )
}

/** « Sécurité »: the crime recorded in each commune, beside that of the communes of its size. */
export function Safety({ zones }: Props) {
  const caveats = sortCaveats(zones, (z) => z.living?.safety.caveats)
  const first = knownOf(zones)[0]?.safety
  return (
    <>
      <Heading>
        Délinquance enregistrée{first && ` · moyenne ${first.from_year}-${first.to_year}`}
      </Heading>
      <ul className="space-y-2">
        {zones.map((z, i) => (
          <ZoneLine key={z.code} zone={z} index={i} tab="securite">
            <span className="text-[11px] text-muted">
              {z.living ? (z.living.peers ?? 'commune de moins de 2 000 habitants') : NO_FIGURE}
            </span>
            <Caveats lines={caveats.own(z)} />
          </ZoneLine>
        ))}
      </ul>
      {first && (
        <ZoneTable
          caption="Faits par an ; dessous, la médiane des communes de même taille"
          zones={zones}
          rows={first.indicators.map(({ key, label, unit }) => ({
            key,
            label: (
              <>
                {label}
                <span className="block text-[11px] text-muted">{unit}</span>
              </>
            ),
            cell: (z) => {
              const i = z.living?.safety.indicators.find((s) => s.key === key)
              if (i?.rate == null) return '—'
              return (
                <>
                  <span className="font-medium">
                    {i.published ? '' : '≈ '}
                    {figure(i.rate)}
                  </span>
                  {i.peers_rate != null && (
                    <span className="block text-[11px] text-muted">{figure(i.peers_rate)}</span>
                  )}
                </>
              )
            },
          }))}
        />
      )}
      <Caveats lines={caveats.shared} />
    </>
  )
}

/** « Santé »: the nearest hospitals, the doctors of the commune and those mapped around. */
export function Health({ zones }: Props) {
  return (
    <>
      <Heading>Hôpitaux les plus proches, à vol d’oiseau · médecins</Heading>
      <ul className="space-y-3">
        {zones.map((z, i) => (
          <ZoneLine key={z.code} zone={z} index={i} tab="sante">
            <dl className="space-y-1 text-xs">
              {z.living ? (
                <>
                  <Line label="Urgences">{hospital(z.living.health.emergency)}</Line>
                  <Line label="Maternité">{hospital(z.living.health.maternity)}</Line>
                  <Line label="Généralistes">
                    {figure(z.living.health.doctors_10k)} pour 10 000 habitants
                    {z.living.health.peers_doctors_10k != null && (
                      <span className="text-muted">
                        {' '}
                        (comparables : {figure(z.living.health.peers_doctors_10k)})
                      </span>
                    )}
                  </Line>
                </>
              ) : (
                <Line label="Hôpitaux">
                  <span className="text-muted italic">
                    {z.errors.living ? 'source indisponible' : NO_FIGURE}
                  </span>
                </Line>
              )}
              <Line label="Autour">
                {z.doctors ? (
                  <>
                    {count(z.doctors.n)} {z.doctors.n > 1 ? 'médecins' : 'médecin'} à moins de{' '}
                    {count(z.doctors.radius_m)} m du centre{' '}
                    <span className="text-muted">(OpenStreetMap)</span>
                  </>
                ) : (
                  <span className="text-muted italic">
                    {z.errors.medecins ? 'source indisponible' : 'centre de la zone inconnu'}
                  </span>
                )}
              </Line>
            </dl>
          </ZoneLine>
        ))}
      </ul>
    </>
  )
}

function Line({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex gap-2">
      <dt className="w-20 shrink-0 text-muted">{label}</dt>
      <dd className="min-w-0 flex-1">{children}</dd>
    </div>
  )
}
