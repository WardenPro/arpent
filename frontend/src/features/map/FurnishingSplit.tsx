import type { ByFurnishing, FurnishingSide } from '../../api/client'
import { formatCount, formatPpsqm, formatPrice } from '../../lib/format'
import { noDearer } from '../../lib/furnished'
import { useNarrowScreen } from '../../lib/screen'
import { pct } from './panels/format'

interface Props {
  split: ByFurnishing
  /** What the two sides compare: the rents when unset. */
  figure?: 'yield'
  /** The rents the figure above rests on, to say how many are in neither side. */
  total?: number
}

/**
 * The furnished and the unfurnished rentals side by side, each with its number
 * of ads. A side with too few ads has no figure, and says so.
 */
export function FurnishingSplit({ split, figure, total = 0 }: Props) {
  const unknown = total - split.furnished.n - split.unfurnished.n
  const Figure = figure === 'yield' ? Yield : Rent
  return (
    <div className="mt-2 text-xs">
      <dl className="grid grid-cols-2 gap-2">
        {(
          [
            ['Meublé', split.furnished],
            ['Non meublé', split.unfurnished],
          ] as const
        ).map(([label, side]) => (
          <div key={label} className="rounded-md bg-panel-hover px-2 py-1.5">
            <dt className="text-muted">{label}</dt>
            <dd>
              {side.rent_ppsqm == null ? (
                <span className="block">pas assez d’annonces</span>
              ) : (
                <Figure side={side} />
              )}
              <span className="block text-muted">{formatCount(side.n, 'annonce', 'annonces')}</span>
            </dd>
          </div>
        ))}
      </dl>
      {inverted(split, figure) && <Inversion />}
      {unknown > 0 && (
        <p className="mt-1 text-[11px] text-muted">
          {formatCount(unknown, 'annonce ne précise', 'annonces ne précisent')} pas : dans le total
          seulement.
        </p>
      )}
    </div>
  )
}

/** Whether a figure shown has the furnished homes at or under the unfurnished ones. */
function inverted({ furnished, unfurnished }: ByFurnishing, figure?: 'yield'): boolean {
  if (figure) return noDearer(furnished.yield_pct, unfurnished.yield_pct)
  return (
    noDearer(furnished.rent_ppsqm, unfurnished.rent_ppsqm) ||
    noDearer(furnished.rent_median, unfurnished.rent_median)
  )
}

/** Why furnished homes can come out cheaper: the medians are not of the same homes. */
export function Inversion() {
  return (
    <p className="mt-1.5 text-[11px] text-muted">
      Les logements comparés ne sont pas les mêmes : à logement égal, un meublé se loue plus cher.
    </p>
  )
}

const FIGURE = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 })

/**
 * The split and the caveats of a map's legend. On a phone, where the legend
 * lies over the map, one line with both figures, and the rest folded under it.
 */
export function LegendSplit({
  split,
  caveats,
}: {
  split?: ByFurnishing | null
  caveats?: string[]
}) {
  const narrow = useNarrowScreen()
  const detail = (
    <>
      {split && <FurnishingSplit split={split} />}
      <Caveats lines={caveats} />
    </>
  )
  if (!narrow) return detail
  if (!split && !caveats?.length) return null
  return (
    <details className="mt-1.5">
      <summary className="cursor-pointer">{split ? sidesLine(split) : 'Annonces comptées'}</summary>
      {detail}
    </details>
  )
}

/** Both sides in one line; the legend's title has the unit. */
function sidesLine({ furnished, unfurnished }: ByFurnishing): string {
  if (furnished.rent_ppsqm == null && unfurnished.rent_ppsqm == null) {
    return 'Meublé ou non : pas assez d’annonces'
  }
  const figure = (side: FurnishingSide) =>
    side.rent_ppsqm == null ? '—' : FIGURE.format(side.rent_ppsqm)
  return `Meublé ${figure(furnished)} · Non meublé ${figure(unfurnished)}`
}

function Rent({ side }: { side: FurnishingSide }) {
  return (
    <>
      <strong className="block font-medium tabular-nums">
        {formatPpsqm(side.rent_ppsqm, 'for_rent')}
      </strong>
      {side.rent_median != null && (
        <span className="block tabular-nums">{formatPrice(side.rent_median, 'for_rent')}</span>
      )}
    </>
  )
}

function Yield({ side }: { side: FurnishingSide }) {
  if (side.yield_pct == null) return <span className="block">pas assez de ventes</span>
  return (
    <>
      <strong className="block font-medium tabular-nums">{pct(side.yield_pct)} brut</strong>
      {side.sale_basis && <span className="block text-muted">ventes : {side.sale_basis}</span>}
    </>
  )
}

/** What the figures above mix or leave out, in the server's words. */
export function Caveats({ lines }: { lines?: string[] }) {
  return lines?.map((line) => (
    <p key={line} className="mt-1.5 text-[11px] text-muted first-letter:uppercase">
      {line}.
    </p>
  ))
}
