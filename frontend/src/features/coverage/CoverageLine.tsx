import { ChevronDown } from 'lucide-react'
import { useCityCoverage } from '../../api/listings'
import type { MapKind } from '../../api/map'
import { CoverageFacts, CoverageStatus, FollowCity } from './CoverageProof'
import { ago } from './wording'

/**
 * Above a town's ads: whether the list can be trusted, in one line; what it
 * rests on unfolds. Nothing while it loads or fails: the ads come first.
 */
export function CoverageLine({ city, kind }: { city: string; kind: MapKind }) {
  const { data } = useCityCoverage(city, kind)
  if (!data) return null
  return (
    <section
      aria-label={`Suivi des annonces : ${city}`}
      className="rounded-xl border border-line bg-panel px-4 py-2.5 text-sm"
    >
      <details className="group">
        <summary className="flex cursor-pointer list-none flex-wrap items-center gap-x-2 gap-y-1 [&::-webkit-details-marker]:hidden">
          <CoverageStatus status={data.status} />
          {data.read_at && <span className="text-muted">lue {ago(data.read_at)}</span>}
          <span className="ml-auto inline-flex items-center gap-1 text-xs text-muted">
            Voir la preuve
            <ChevronDown size={14} aria-hidden className="group-open:rotate-180" />
          </span>
        </summary>
        <CoverageFacts coverage={data} />
      </details>
      <FollowCity coverage={data} />
    </section>
  )
}
