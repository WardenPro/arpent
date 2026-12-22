import { Scale, X } from 'lucide-react'
import { formatPpsqm } from '../../../lib/format'
import { FurnishingSplit } from '../../map/FurnishingSplit'
import { FromOurAds } from '../../map/LegendRents'
import type { RentFigures } from '../../map/rents'
import type { MapZone } from './slots'

/** The zone under the last click: its name, its €/m², and « Comparer ». */
export function ZoneCard({
  zone,
  rental,
  codes,
  max,
  onCompare,
  onClose,
}: {
  zone: MapZone
  rental?: boolean
  codes: string[]
  /** How many zones the comparison takes at most. */
  max: number
  onCompare: () => void
  onClose: () => void
}) {
  const kind = zone.source === 'section' ? 'Section' : 'Commune'
  const inside = codes.includes(zone.code)
  const full = !inside && codes.length >= max
  return (
    <section
      aria-label={`Zone : ${zone.label}`}
      className="w-72 max-w-full rounded-xl border border-line bg-bg/95 p-3 text-sm shadow-lg backdrop-blur"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-[11px] font-semibold tracking-widest text-muted uppercase">{kind}</p>
          <h2 className="truncate font-semibold">{zone.label}</h2>
          {rental && zone.estimated && zone.rents ? (
            <Estimated rents={zone.rents} />
          ) : (
            <p className="text-muted">
              {zone.value != null
                ? `Médiane ${formatPpsqm(zone.value, rental ? 'for_rent' : undefined)}`
                : 'Pas de médiane'}
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Fermer"
          className="-mt-1 -mr-1 rounded p-1 text-muted hover:bg-panel-hover"
        >
          <X size={16} />
        </button>
      </div>
      {rental && zone.rents?.split && !!zone.rents.rents && (
        <FurnishingSplit split={zone.rents.split} total={zone.rents.rents} />
      )}
      <button
        type="button"
        onClick={onCompare}
        disabled={inside || full}
        className="mt-2 inline-flex items-center gap-1.5 rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover disabled:cursor-not-allowed disabled:bg-panel-hover disabled:text-muted"
      >
        <Scale size={14} aria-hidden="true" />
        {inside ? 'Déjà comparée' : 'Comparer'}
      </button>
      {full && (
        <p className="mt-1 text-xs text-muted">
          {max} zones au plus : retirez-en une pour comparer celle-ci.
        </p>
      )}
      {!inside && !full && codes.length === 0 && (
        <p className="mt-1 text-xs text-muted">La première zone comparée sert de référence.</p>
      )}
    </section>
  )
}

/** The rents of a commune: the national estimate, then the median of our ads. */
function Estimated({ rents }: { rents: RentFigures }) {
  const { reference_ppsqm: estimate, median_ppsqm: median } = rents
  return (
    <>
      {estimate != null && <p>Loyer estimé {formatPpsqm(estimate, 'for_rent')}</p>}
      {median != null && (
        <p className="text-muted">Nos annonces : {formatPpsqm(median, 'for_rent')}</p>
      )}
      {estimate == null && (median != null ? <FromOurAds /> : <p>Pas de loyer connu</p>)}
    </>
  )
}
