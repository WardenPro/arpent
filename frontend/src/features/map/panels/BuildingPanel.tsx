import { ChevronDown, Pin, PinOff, X } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import {
  useBuilding,
  type BuildingFloor,
  type BuildingSaleYear,
  type BuildingSheet,
  type LatLng,
} from '../../../api/map'
import { Skeleton, SkeletonGroup, SkeletonText } from '../../../components/Skeleton'
import {
  DPE_COLORS,
  DPE_TEXT,
  NOT_GIVEN,
  count,
  dayOf,
  euros,
  monthOf,
  plural,
  ppsqm,
  surface,
} from './format'

type Props = {
  point: LatLng
  onClose: () => void
  /** Controlled pin; without it the panel keeps its own. */
  pinned?: boolean
  onPinnedChange?: (pinned: boolean) => void
  /** Offered as « Comparer la section » when the parcel's section is known. */
  onCompareSection?: (code: string) => void
  className?: string
}

const SOURCE_NAMES: Record<string, string> = {
  parcelle: 'cadastre',
  plu: 'PLU',
  rnb: 'RNB',
  bdnb: 'BDNB',
  dpe: 'DPE',
  dvf: 'DVF',
}

/**
 * « Fiche bâtiment »: what the open data knows of the building under a point —
 * the section and commune medians, the building's facts (BDNB), its DPE floor
 * by floor and the parcel's sales year by year. A fact no source fills reads
 * « non renseigné ».
 */
export function BuildingPanel({
  point,
  onClose,
  pinned,
  onPinnedChange,
  onCompareSection,
  className = '',
}: Props) {
  const query = useBuilding(point)
  const [ownPin, setOwnPin] = useState(false)
  const isPinned = pinned ?? ownPin
  const togglePin = () => {
    setOwnPin(!isPinned)
    onPinnedChange?.(!isPinned)
  }
  const sheet = query.data

  return (
    <aside
      aria-label="Fiche bâtiment"
      className={`flex max-h-full w-[24rem] max-w-full flex-col rounded-xl border border-line bg-bg/95 text-fg shadow-lg backdrop-blur ${className}`}
    >
      <header className="flex items-start gap-2 border-b border-line p-4">
        <div className="min-w-0 flex-1">
          <h2 className="text-base font-semibold">Fiche bâtiment</h2>
          <p className="truncate text-xs text-muted">
            {sheet ? sheet.id : `${point.lat.toFixed(5)}, ${point.lng.toFixed(5)}`}
          </p>
          {sheet?.address && <p className="truncate text-xs text-muted">{sheet.address}</p>}
        </div>
        <button
          type="button"
          onClick={togglePin}
          aria-pressed={isPinned}
          aria-label={isPinned ? 'Détacher la fiche' : 'Épingler la fiche'}
          className="rounded p-1 text-muted hover:bg-panel-hover aria-pressed:text-accent-fg"
        >
          {isPinned ? <PinOff size={16} /> : <Pin size={16} />}
        </button>
        <button
          type="button"
          onClick={onClose}
          aria-label="Fermer la fiche"
          className="rounded p-1 text-muted hover:bg-panel-hover"
        >
          <X size={16} />
        </button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {query.isPending ? (
          <SkeletonGroup label="Chargement de la fiche…" className="space-y-4">
            <div className="grid grid-cols-2 gap-2">
              <Skeleton className="h-16" />
              <Skeleton className="h-16" />
            </div>
            <SkeletonText lines={5} />
          </SkeletonGroup>
        ) : query.isError || !sheet ? (
          <p role="alert" className="text-sm text-muted">
            Fiche indisponible pour le moment.{' '}
            <button type="button" onClick={() => void query.refetch()} className="underline">
              Réessayer
            </button>
          </p>
        ) : (
          <Sheet sheet={sheet} onCompareSection={onCompareSection} />
        )}
      </div>
    </aside>
  )
}

function Sheet({
  sheet,
  onCompareSection,
}: {
  sheet: BuildingSheet
  onCompareSection?: (code: string) => void
}) {
  const b = sheet.building
  const failed = Object.keys(sheet.errors).map((k) => SOURCE_NAMES[k] ?? k)
  const section = sheet.parcel?.section_code
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-2">
        <Tile value={sheet.section_median?.median_ppsqm} label="Médiane section" />
        <Tile value={sheet.commune_median?.median_ppsqm} label="Médiane commune" />
      </div>
      {section && onCompareSection && (
        <button
          type="button"
          onClick={() => onCompareSection(section)}
          className="rounded-md border border-line px-3 py-1 text-sm hover:bg-panel-hover"
        >
          Comparer la section
        </button>
      )}
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        <Fact term="Logements" value={b?.logements} />
        <Fact term="Niveaux" value={b?.niveaux} />
        <Fact
          term="Période de construction"
          value={
            b?.periode
              ? `${b.periode}${b.annee_construction ? ` (${b.annee_construction})` : ''}`
              : null
          }
        />
        <Fact
          term="Parcelle (m²)"
          value={sheet.parcel?.contenance_m2 != null ? count(sheet.parcel.contenance_m2) : null}
        />
        <Fact
          term="Zone PLU"
          value={
            sheet.zoning?.zone
              ? `${sheet.zoning.zone}${sheet.zoning.label_long ? ` · ${sheet.zoning.label_long}` : ''}`
              : null
          }
        />
      </dl>
      <Dpe floors={sheet.dpe.floors} total={sheet.dpe.total} />
      <Sales
        years={sheet.sales.years}
        total={sheet.sales.total}
        available={sheet.sales.available}
      />
      {failed.length > 0 && (
        <p className="text-xs text-muted">Sources indisponibles : {failed.join(', ')}.</p>
      )}
    </div>
  )
}

function Tile({ value, label }: { value: number | null | undefined; label: string }) {
  return (
    <div className="rounded-lg bg-panel p-3">
      <p className="text-lg font-semibold tabular-nums">{ppsqm(value)}</p>
      <p className="text-[11px] tracking-wider text-muted uppercase">{label}</p>
    </div>
  )
}

function Fact({ term, value }: { term: string; value: ReactNode | null | undefined }) {
  return (
    <>
      <dt className="text-muted">{term}</dt>
      <dd className={value == null ? 'text-muted italic' : ''}>{value ?? NOT_GIVEN}</dd>
    </>
  )
}

function Badge({ letter, title }: { letter: string | null | undefined; title: string }) {
  if (!letter) return <span className="w-5 text-center text-muted">–</span>
  return (
    <span
      title={`${title} ${letter}`}
      aria-label={`${title} ${letter}`}
      className="grid h-5 w-5 place-items-center rounded text-[10px] font-bold"
      style={{ background: DPE_COLORS[letter], color: DPE_TEXT[letter] }}
    >
      {letter}
    </span>
  )
}

/** A heading that folds its list; open by default when short. */
function Fold({
  title,
  open: initial,
  children,
}: {
  title: string
  open: boolean
  children: ReactNode
}) {
  const [open, setOpen] = useState(initial)
  return (
    <li>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-1 py-1 text-left text-sm font-medium"
      >
        <ChevronDown size={14} className={`transition-transform ${open ? '' : '-rotate-90'}`} />
        {title}
      </button>
      {open && children}
    </li>
  )
}

function Dpe({ floors, total }: { floors: BuildingFloor[]; total: number }) {
  return (
    <section aria-label="Biens (DPE)">
      <h3 className="mb-1 text-[11px] font-semibold tracking-wider text-muted uppercase">
        {plural(total, 'bien', 'biens')} (DPE)
      </h3>
      {total === 0 ? (
        <p className="text-sm text-muted">Aucun DPE à cette adresse.</p>
      ) : (
        <ul>
          {floors.map((f) => (
            <Fold
              key={f.label}
              title={`${f.label} · ${plural(f.items.length, 'logement', 'logements')}`}
              open={floors.length === 1}
            >
              <ul className="mb-2 space-y-1 pl-5">
                {f.items.map((d, i) => (
                  <li key={i} className="flex flex-wrap items-center gap-x-2 text-xs">
                    <Badge letter={d.etiquette_dpe} title="DPE" />
                    <Badge letter={d.etiquette_ges} title="GES" />
                    <span className="tabular-nums">{surface(d.surface)}</span>
                    <span className="tabular-nums">
                      {d.conso_kwh_m2 != null ? `${count(d.conso_kwh_m2)} kWh/m²` : '—'}
                    </span>
                    <span className="text-muted">{d.energie ?? NOT_GIVEN}</span>
                    <span className="text-muted">DPE {monthOf(d.date)}</span>
                  </li>
                ))}
              </ul>
            </Fold>
          ))}
        </ul>
      )}
    </section>
  )
}

function Sales({
  years,
  total,
  available,
}: {
  years: BuildingSaleYear[]
  total: number
  available: boolean
}) {
  return (
    <section aria-label="Ventes de la parcelle">
      <h3 className="mb-1 text-[11px] font-semibold tracking-wider text-muted uppercase">
        {plural(total, 'vente', 'ventes')}
      </h3>
      {!available ? (
        <p className="text-sm text-muted">
          Ventes de la parcelle non disponibles : la base DVF n’a pas encore les identifiants de
          parcelle.
        </p>
      ) : total === 0 ? (
        <p className="text-sm text-muted">Aucune vente DVF sur cette parcelle.</p>
      ) : (
        <ul>
          {years.map((y, i) => (
            <Fold
              key={y.year}
              title={`${y.year} · ${plural(y.n, 'vente', 'ventes')} · médiane ${ppsqm(y.median_ppsqm)}`}
              open={i === 0}
            >
              <ul className="mb-2 space-y-1 pl-5">
                {y.sales.map((s, k) => (
                  <li key={k} className="flex flex-wrap gap-x-3 text-xs tabular-nums">
                    <span>{dayOf(s.date)}</span>
                    <span className="font-medium">{euros(s.price)}</span>
                    <span>{ppsqm(s.ppsqm)}</span>
                    <span>{surface(s.surface)}</span>
                    <span className="text-muted">
                      {s.type_local ?? NOT_GIVEN}
                      {s.lots > 1 ? ` · ${s.lots} lots` : ''}
                    </span>
                  </li>
                ))}
              </ul>
            </Fold>
          ))}
        </ul>
      )}
    </section>
  )
}
