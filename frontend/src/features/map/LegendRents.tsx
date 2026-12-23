import type { ByFurnishing, MapReference } from '../../api/client'
import { formatCount } from '../../lib/format'
import { useNarrowScreen } from '../../lib/screen'
import { Caveats, FurnishingSplit } from './FurnishingSplit'
import { ourAds, rate, sidesLine, sourceLine, type RentFigures } from './rents'

/** Said of a place the national map does not cover: its colour is that of our ads. */
export function FromOurAds() {
  return (
    <p className="mt-1.5 text-[11px] text-muted">
      Pas de loyer estimé ici : la couleur est celle de nos annonces.
    </p>
  )
}

/** How to read estimates and ads side by side: too long to lie open over the map. */
export function FoldedCaveats({
  lines,
  summary = 'Comment lire ces loyers',
}: {
  lines?: string[]
  summary?: string
}) {
  if (!lines?.length) return null
  return (
    <details className="mt-1.5 text-[11px] text-muted">
      <summary className="cursor-pointer">{summary}</summary>
      <Caveats lines={lines} />
    </details>
  )
}

type LegendProps = {
  /** The estimates the map is coloured with; none, and the rents above are our ads'. */
  reference?: MapReference | null
  /** The rents of our ads over the zone; unset when it has no figure at all. */
  zone?: RentFigures
  /** The ads now online in the zone, when the legend counts them. */
  online?: number
  split?: ByFurnishing | null
  caveats?: string[]
}

/**
 * Under a rental legend's colours: where the estimates come from, then our
 * own ads, apart, with their furnished and unfurnished sides and what they
 * mix. On a phone, where the legend lies over the map, one line and the rest
 * folded under it.
 */
export function LegendRents({ reference, zone, online, split, caveats }: LegendProps) {
  const narrow = useNarrowScreen()
  const counted = zone?.median_ppsqm != null
  // Coloured by the estimates, a zone may have no ad to split.
  const sides = reference && !counted ? null : split
  const detail = (
    <>
      {reference && (
        <>
          <p className="mt-2 text-[11px] text-muted">{sourceLine(reference)}.</p>
          <p className="mt-2 border-t border-line pt-2">
            Nos annonces : {counted ? ourAds(zone) : 'pas assez de loyers dans la zone'}
            {online !== undefined && ` · ${formatCount(online, 'annonce', 'annonces')} en ligne`}
          </p>
        </>
      )}
      {sides && <FurnishingSplit split={sides} />}
      {reference ? <FoldedCaveats lines={caveats} /> : <Caveats lines={caveats} />}
    </>
  )
  if (!narrow) return detail
  if (!reference && !sides && !caveats?.length) return null
  const line = reference
    ? counted
      ? `Nos annonces : ${rate(zone.median_ppsqm!)}`
      : 'Source des loyers estimés'
    : sides
      ? sidesLine(sides)
      : 'Annonces comptées'
  return (
    <details className="mt-1.5">
      <summary className="cursor-pointer">{line}</summary>
      {detail}
    </details>
  )
}
