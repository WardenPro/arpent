import { TrainFront } from 'lucide-react'
import type { ListingCard } from '../../api/client'
import { PROXIMITY_CAVEAT, proximityLine, type SchoolLevel } from '../../lib/format'

/**
 * « Gare 450 m · École 200 m » under an ad: the stored straight-line
 * distances to the nearest train station and school. Nothing when none was
 * computed. The caveat (a blurred position) rides along as its title.
 */
export function ProximityLine({
  proximity,
  schoolLevel,
  className = '',
}: {
  proximity: ListingCard['proximity']
  schoolLevel?: SchoolLevel | null
  className?: string
}) {
  const line = proximityLine(proximity, schoolLevel)
  if (!line) return null
  const station = proximity?.station_name ? `Gare la plus proche : ${proximity.station_name}. ` : ''
  return (
    <p
      className={`flex items-center gap-1 text-sm text-muted ${className}`}
      title={`${station}${PROXIMITY_CAVEAT}`}
      data-testid="proximity"
    >
      <TrainFront size={13} aria-hidden="true" className="shrink-0" />
      <span className="truncate">{line}</span>
    </p>
  )
}
