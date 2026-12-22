import { Star, Trash2, X } from 'lucide-react'
import { useState, type KeyboardEvent, type ReactNode } from 'react'
import { useZoneCompare, type CompareTab, type SectionKind, type Zone } from '../../../api/map'
import { Caveats, FurnishingSplit } from '../FurnishingSplit'
import { Skeleton, SkeletonGroup } from '../../../components/Skeleton'
import {
  DPE_COLORS,
  DPE_LETTERS,
  DPE_TEXT,
  ZONE_COLORS,
  count,
  pct,
  plural,
  ppsqm,
  signedPct,
} from './format'

type Props = {
  /** One to four codes: INSEE (« 33063 ») and/or sections (« 33063000HT »); the first is the reference. */
  codes: string[]
  /** Called with the new order (reference first) or without a removed zone. */
  onCodesChange: (codes: string[]) => void
  onClose: () => void
  kind?: SectionKind
  /** The rentals behind the rents and the yields: all of them when unset. */
  furnished?: boolean
  className?: string
}

// The tabs as the API lists them; before it answers, the same twelve, all off.
const FALLBACK_TABS: CompareTab[] = [
  'Prix',
  'Évolution',
  'Loyers',
  'Rendement',
  'Négociation',
  'Tension',
  'DPE',
  'Vacance',
  'Revenus',
  'Sécurité',
  'Taxe foncière',
  'Médecins',
].map((label) => ({ key: label, label, available: false }))

// Which source of a zone feeds which tab (the keys of `zone.errors`).
const SOURCE: Record<string, string> = {
  prix: 'dvf',
  evolution: 'dvf',
  dpe: 'dpe',
  loyers: 'loyers',
  rendement: 'loyers',
  medecins: 'medecins',
}

/**
 * « Zones comparables »: two to four zones side by side, tab by tab. Only the
 * tabs a real dataset backs are enabled; the others stay listed, greyed,
 * « donnée non disponible » — no figure is ever made up.
 */
export function ZoneComparePanel({
  codes,
  onCodesChange,
  onClose,
  kind,
  furnished,
  // Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
  className = '',
}: Props) {
  const query = useZoneCompare(codes, kind, furnished)
  const [tab, setTab] = useState('prix')
  const tabs = query.data?.tabs ?? FALLBACK_TABS
  const byCode = new Map((query.data?.zones ?? []).map((z) => [z.code, z]))
  const zones = codes.map((c) => byCode.get(c)).filter((z): z is Zone => z !== undefined)
  const enabled = tabs.filter((t) => t.available)
  const current = enabled.find((t) => t.key === tab) ?? enabled[0]

  const remove = (code: string) => {
    const next = codes.filter((c) => c !== code)
    if (next.length) onCodesChange(next)
    else onClose()
  }
  const makeReference = (code: string) => onCodesChange([code, ...codes.filter((c) => c !== code)])

  const onTabKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!current || (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft')) return
    const i = enabled.indexOf(current)
    const next = enabled[(i + (e.key === 'ArrowRight' ? 1 : enabled.length - 1)) % enabled.length]
    if (next) {
      setTab(next.key)
      document.getElementById(`zc-tab-${next.key}`)?.focus()
    }
  }

  return (
    <section
      aria-label="Zones comparables"
      className={`w-[26rem] max-w-full rounded-xl border border-line bg-bg/95 p-4 text-fg shadow-lg backdrop-blur ${className}`}
    >
      <div className="flex items-start justify-between gap-2">
        <h2 className="text-xs font-semibold tracking-widest text-muted uppercase">
          Zones comparables
        </h2>
        <button
          type="button"
          onClick={onClose}
          aria-label="Fermer la comparaison"
          className="-mt-1 rounded p-1 text-muted hover:bg-panel-hover"
        >
          <X size={16} />
        </button>
      </div>

      <ul aria-label="Zones comparées" className="mt-3 flex flex-wrap gap-2">
        {codes.map((code, i) => {
          const label = byCode.get(code)?.label ?? code
          return (
            <li
              key={code}
              className="flex items-center gap-1.5 rounded-full border border-line py-0.5 pr-1 pl-2 text-xs"
            >
              <span
                aria-hidden
                className="h-2.5 w-2.5 shrink-0 rounded-full"
                style={{ background: ZONE_COLORS[i] }}
              />
              <span>
                {label}
                {i === 0 && <span className="text-muted"> (réf.)</span>}
              </span>
              <button
                type="button"
                onClick={() => makeReference(code)}
                disabled={i === 0}
                aria-label={`Prendre ${label} comme référence`}
                title="Référence"
                className="rounded p-0.5 text-muted hover:bg-panel-hover disabled:opacity-40"
              >
                <Star size={12} fill={i === 0 ? 'currentColor' : 'none'} />
              </button>
              <button
                type="button"
                onClick={() => remove(code)}
                aria-label={`Retirer ${label}`}
                title="Retirer"
                className="rounded p-0.5 text-muted hover:bg-panel-hover"
              >
                <Trash2 size={12} />
              </button>
            </li>
          )
        })}
      </ul>

      <div
        role="tablist"
        aria-label="Indicateurs"
        onKeyDown={onTabKey}
        className="-mx-1 mt-3 flex gap-1 overflow-x-auto px-1 pb-1"
      >
        {tabs.map((t) => {
          const selected = current?.key === t.key && t.available
          return (
            <button
              key={t.key}
              id={`zc-tab-${t.key}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls="zc-tabpanel"
              tabIndex={selected ? 0 : -1}
              disabled={!t.available}
              aria-label={t.available ? undefined : `${t.label} (donnée non disponible)`}
              title={t.available ? (t.source ?? undefined) : 'donnée non disponible'}
              onClick={() => setTab(t.key)}
              className="shrink-0 rounded-md px-2 py-1 text-xs whitespace-nowrap aria-selected:bg-panel-hover aria-selected:font-medium disabled:cursor-not-allowed disabled:text-muted disabled:line-through disabled:decoration-muted/60"
            >
              {t.label}
            </button>
          )
        })}
      </div>
      <p className="mt-1 text-[11px] text-muted">Barrés : donnée non disponible.</p>

      <div
        id="zc-tabpanel"
        role="tabpanel"
        aria-labelledby={current ? `zc-tab-${current.key}` : undefined}
        aria-busy={query.isFetching}
        className="mt-3"
      >
        {query.isPending ? (
          <SkeletonGroup label="Chargement de la comparaison…" className="space-y-3">
            {codes.map((c) => (
              <Skeleton key={c} className="h-6 w-full" />
            ))}
          </SkeletonGroup>
        ) : query.isError && !query.data ? (
          <p role="alert" className="text-sm text-muted">
            Comparaison indisponible pour le moment.{' '}
            <button type="button" onClick={() => void query.refetch()} className="underline">
              Réessayer
            </button>
          </p>
        ) : current ? (
          <TabBody tab={current.key} zones={zones} furnished={furnished} />
        ) : null}
      </div>
    </section>
  )
}

type RentalProps = { zones: Zone[]; furnished?: boolean }

function TabBody({ tab, zones, furnished }: RentalProps & { tab: string }) {
  switch (tab) {
    case 'prix':
      return <Prices zones={zones} />
    case 'evolution':
      return <Evolution zones={zones} />
    case 'dpe':
      return <Dpe zones={zones} />
    case 'loyers':
      return <Rents zones={zones} furnished={furnished} />
    case 'rendement':
      return <Yields zones={zones} furnished={furnished} />
    case 'medecins':
      return <Doctors zones={zones} />
    default:
      return <p className="text-sm text-muted">Donnée non disponible.</p>
  }
}

function Heading({ children }: { children: ReactNode }) {
  return (
    <h3 className="mb-2 text-[11px] font-semibold tracking-wider text-muted uppercase">
      {children}
    </h3>
  )
}

/** One zone's line: colour, name, then the tab's figure — or why there is none. */
function ZoneLine({
  zone,
  index,
  tab,
  children,
}: {
  zone: Zone
  index: number
  tab: string
  children: ReactNode
}) {
  const failed = zone.errors[SOURCE[tab] ?? '']
  return (
    <li className="text-sm">
      <div className="flex items-center gap-2">
        <span
          aria-hidden
          className="h-2.5 w-2.5 shrink-0 rounded-full"
          style={{ background: ZONE_COLORS[index] }}
        />
        <span className="min-w-0 flex-1 truncate">{zone.label}</span>
      </div>
      <div className="mt-1 pl-4.5">
        {!zone.found ? (
          <span className="text-muted italic">zone inconnue</span>
        ) : failed ? (
          <span className="text-muted italic">source indisponible</span>
        ) : (
          children
        )}
      </div>
    </li>
  )
}

const gapNumber = new Intl.NumberFormat('fr-FR', {
  signDisplay: 'exceptZero',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})

function Gap({ value, unit }: { value: number; unit: '%' | 'points' }) {
  return (
    <span className="block text-xs text-muted tabular-nums">
      {gapNumber.format(value).replace('-', '−')} {unit} par rapport à la réf.
    </span>
  )
}

function Prices({ zones }: { zones: Zone[] }) {
  const ref = zones[0]
  const base = ref?.found && !ref.errors.dvf ? (ref.prices?.median ?? 0) : 0
  const priced = zones.flatMap((z) =>
    z.prices?.p25 != null && z.prices.p75 != null ? [z.prices] : [],
  )
  const lo = Math.min(...priced.map((p) => p.p25 as number))
  const hi = Math.max(...priced.map((p) => p.p75 as number))
  const span = hi - lo || 1
  const at = (v: number) => `${(((v - lo) / span) * 90 + 5).toFixed(1)}%`
  return (
    <>
      <Heading>Prix ventes €/m² · P25 · médiane · P75</Heading>
      <ul className="space-y-3">
        {zones.map((z, i) => {
          const p = z.prices
          return (
            <ZoneLine key={z.code} zone={z} index={i} tab="prix">
              {p?.median != null && p.p25 != null && p.p75 != null ? (
                <div
                  className="flex items-center gap-3"
                  aria-label={`P25 ${ppsqm(p.p25)}, médiane ${ppsqm(p.median)}, P75 ${ppsqm(p.p75)}, ${plural(p.n, 'vente', 'ventes')}`}
                >
                  <div className="relative h-2 flex-1 rounded-full bg-panel-hover">
                    <div
                      data-testid="price-range"
                      className="absolute inset-y-0 rounded-full opacity-60"
                      style={{
                        left: at(p.p25),
                        width: `calc(${at(p.p75)} - ${at(p.p25)})`,
                        background: ZONE_COLORS[i],
                      }}
                    />
                    <div
                      data-testid="price-median"
                      className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-bg"
                      style={{ left: at(p.median), background: ZONE_COLORS[i] }}
                    />
                  </div>
                  <span className="w-28 text-right font-medium tabular-nums">
                    {ppsqm(p.median)}
                  </span>
                </div>
              ) : (
                <span className="text-muted">pas de vente retenue</span>
              )}
              {p?.n ? (
                <span className="text-[11px] text-muted">{plural(p.n, 'vente', 'ventes')}</span>
              ) : null}
              {i > 0 && p?.median != null && base > 0 && (
                <Gap value={(100 * (p.median - base)) / base} unit="%" />
              )}
            </ZoneLine>
          )
        })}
      </ul>
    </>
  )
}

const W = 320
const H = 120
const PAD = 14

function Evolution({ zones }: { zones: Zone[] }) {
  const ref = zones[0]
  const base = ref?.found && !ref.errors.dvf ? ref.evolution : null
  const years = [
    ...new Set(zones.flatMap((z) => z.evolution?.years.map((y) => y.year) ?? [])),
  ].sort()
  const values = zones.flatMap(
    (z) => z.evolution?.years.flatMap((y) => (y.median != null ? [y.median] : [])) ?? [],
  )
  const lo = Math.min(...values)
  const hi = Math.max(...values)
  const x = (year: number) =>
    years.length > 1 ? PAD + (years.indexOf(year) / (years.length - 1)) * (W - 2 * PAD) : W / 2
  const y = (v: number) => (hi > lo ? H - PAD - ((v - lo) / (hi - lo)) * (H - 2 * PAD) : H / 2)
  return (
    <>
      <Heading>Évolution du prix · médiane annuelle</Heading>
      {values.length ? (
        <svg
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={`Médiane annuelle de ${years[0]} à ${years[years.length - 1]}`}
          className="mb-2 w-full"
        >
          <line x1={PAD} x2={W - PAD} y1={H - PAD} y2={H - PAD} className="stroke-line" />
          <text x={PAD} y={H - 2} className="fill-muted text-[9px]">
            {years[0]}
          </text>
          <text x={W - PAD} y={H - 2} textAnchor="end" className="fill-muted text-[9px]">
            {years[years.length - 1]}
          </text>
          <text x={PAD} y={10} className="fill-muted text-[9px]">
            {ppsqm(hi)}
          </text>
          {zones.map((z, i) => {
            const pts = (z.evolution?.years ?? []).flatMap((p) =>
              p.median != null ? [[x(p.year), y(p.median)] as const] : [],
            )
            return (
              <g key={z.code} data-testid="evolution-line" data-zone={z.code}>
                <polyline
                  points={pts.map(([a, b]) => `${a.toFixed(1)},${b.toFixed(1)}`).join(' ')}
                  fill="none"
                  stroke={ZONE_COLORS[i]}
                  strokeWidth={2}
                />
                {pts.map(([a, b]) => (
                  <circle key={a} cx={a} cy={b} r={2.5} fill={ZONE_COLORS[i]} />
                ))}
              </g>
            )
          })}
        </svg>
      ) : null}
      <ul className="space-y-2">
        {zones.map((z, i) => {
          const e = z.evolution
          return (
            <ZoneLine key={z.code} zone={z} index={i} tab="evolution">
              {e?.change_pct != null ? (
                <span>
                  <span className="font-medium tabular-nums">{signedPct(e.change_pct)}</span>{' '}
                  <span className="text-muted">
                    de {e.from_year} à {e.to_year}
                  </span>
                  {i > 0 &&
                    base?.change_pct != null &&
                    (e.from_year === base.from_year && e.to_year === base.to_year ? (
                      <Gap value={e.change_pct - base.change_pct} unit="points" />
                    ) : (
                      <span className="block text-xs text-muted">
                        Période différente de la réf.
                      </span>
                    ))}
                </span>
              ) : (
                <span className="text-muted">pas assez de ventes par année</span>
              )}
            </ZoneLine>
          )
        })}
      </ul>
    </>
  )
}

function Dpe({ zones }: { zones: Zone[] }) {
  return (
    <>
      <Heading>DPE · répartition A → G · % passoires</Heading>
      <ul className="space-y-3">
        {zones.map((z, i) => {
          const d = z.dpe
          return (
            <ZoneLine key={z.code} zone={z} index={i} tab="dpe">
              {d && d.total > 0 ? (
                <>
                  <div className="flex items-center gap-3">
                    <div
                      className="flex h-3 flex-1 overflow-hidden rounded"
                      role="img"
                      aria-label={DPE_LETTERS.map(
                        (l) => `${l} ${pct((100 * (d.counts[l] ?? 0)) / d.total)}`,
                      ).join(', ')}
                    >
                      {DPE_LETTERS.map((l) => {
                        const n = d.counts[l] ?? 0
                        return n ? (
                          <div
                            key={l}
                            data-testid={`dpe-${l}`}
                            style={{
                              width: `${(100 * n) / d.total}%`,
                              background: DPE_COLORS[l],
                            }}
                          />
                        ) : null
                      })}
                    </div>
                    <span className="w-28 text-right font-medium tabular-nums">
                      {pct(d.passoires_pct)} F+G
                    </span>
                  </div>
                  <span className="text-[11px] text-muted">
                    {plural(d.total, 'DPE', 'DPE')} ·{' '}
                    {d.scope === 'section_bbox' ? 'emprise de la section' : 'toute la commune'}
                  </span>
                </>
              ) : (
                <span className="text-muted">aucun DPE</span>
              )}
            </ZoneLine>
          )
        })}
      </ul>
      <ul aria-label="Étiquettes DPE" className="mt-3 flex gap-1">
        {DPE_LETTERS.map((l) => (
          <li
            key={l}
            className="grid h-5 w-5 place-items-center rounded text-[10px] font-bold"
            style={{ background: DPE_COLORS[l], color: DPE_TEXT[l] }}
          >
            {l}
          </li>
        ))}
      </ul>
    </>
  )
}

/** « meublées » or « non meublées », when one side of the rentals was asked for. */
const sideName = (furnished?: boolean) =>
  furnished === undefined ? '' : furnished ? 'meublées' : 'non meublées'

/**
 * The caveats of each zone, and apart those several zones share word for word:
 * said once under the list rather than again and again.
 */
function sortCaveats(zones: Zone[], of: (z: Zone) => string[] | undefined) {
  const all = zones.flatMap((z) => of(z) ?? [])
  const shared = [...new Set(all.filter((line, i) => all.indexOf(line) !== i))]
  return { shared, own: (z: Zone) => (of(z) ?? []).filter((line) => !shared.includes(line)) }
}

function Rents({ zones, furnished }: RentalProps) {
  const side = sideName(furnished)
  const caveats = sortCaveats(zones, (z) => z.rents?.caveats)
  return (
    <>
      <Heading>Loyers demandés €/m²/mois · annonces {side && `${side} `}en cache</Heading>
      <ul className="space-y-2">
        {zones.map((z, i) => (
          <ZoneLine key={z.code} zone={z} index={i} tab="loyers">
            {z.rents && z.rents.n > 0 ? (
              <>
                <span className="font-medium tabular-nums">
                  {z.rents.median_ppsqm != null
                    ? `${z.rents.median_ppsqm.toLocaleString('fr-FR')} €/m²`
                    : '—'}
                </span>{' '}
                <span className="text-muted">
                  · {plural(z.rents.n, 'annonce', 'annonces')} · commune
                </span>
                {z.rents.by_furnishing && <FurnishingSplit split={z.rents.by_furnishing} />}
              </>
            ) : (
              <span className="text-muted">
                aucune location {side && `${side.slice(0, -1)} `}en cache
              </span>
            )}
            {/* Even over no rent: the ads a filter leaves out may be why. */}
            <Caveats lines={caveats.own(z)} />
          </ZoneLine>
        ))}
      </ul>
      <Caveats lines={caveats.shared} />
    </>
  )
}

function Yields({ zones, furnished }: RentalProps) {
  const side = sideName(furnished)
  const caveats = sortCaveats(zones, (z) => z.yield?.caveats)
  return (
    <>
      <Heading>
        Rendement brut · loyers demandés{side && ` (locations ${side})`} / ventes signées
      </Heading>
      <ul className="space-y-2">
        {zones.map((z, i) => {
          const y = z.yield
          return (
            <ZoneLine key={z.code} zone={z} index={i} tab="rendement">
              {y?.gross_yield_pct != null ? (
                <span>
                  <span className="font-medium tabular-nums">{pct(y.gross_yield_pct)}</span>{' '}
                  <span className="text-muted">brut · commune</span>
                </span>
              ) : (
                <span className="text-muted">
                  pas assez de données ({plural(y?.n_rents ?? 0, 'loyer', 'loyers')},{' '}
                  {plural(y?.n_sales ?? 0, 'vente', 'ventes')})
                </span>
              )}
              {y?.by_furnishing && y.n_rents > 0 && (
                <FurnishingSplit split={y.by_furnishing} figure="yield" />
              )}
              <Caveats lines={caveats.own(z)} />
            </ZoneLine>
          )
        })}
      </ul>
      <Caveats lines={caveats.shared} />
    </>
  )
}

function Doctors({ zones }: { zones: Zone[] }) {
  return (
    <>
      <Heading>Médecins · OpenStreetMap</Heading>
      <ul className="space-y-2">
        {zones.map((z, i) => (
          <ZoneLine key={z.code} zone={z} index={i} tab="medecins">
            {z.doctors ? (
              <span>
                <span className="font-medium tabular-nums">{count(z.doctors.n)}</span>{' '}
                <span className="text-muted">
                  {z.doctors.n > 1 ? 'médecins' : 'médecin'} à moins de {count(z.doctors.radius_m)}{' '}
                  m du centre
                </span>
              </span>
            ) : (
              <span className="text-muted">centre de la zone inconnu</span>
            )}
          </ZoneLine>
        ))}
      </ul>
    </>
  )
}
