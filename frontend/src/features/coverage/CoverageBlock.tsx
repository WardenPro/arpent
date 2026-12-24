import { useCommuneCoverage, type MapKind } from '../../api/map'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { CoverageFacts, CoverageStatus, FollowCity } from './CoverageProof'

/** « Suivi des annonces » of a clicked commune: is it read, and since when. */
export function CoverageBlock({ insee, kind }: { insee: string; kind: MapKind }) {
  const { data, isPending } = useCommuneCoverage(insee, kind)
  return (
    <section aria-label="Suivi des annonces" className="mt-3 border-t border-line pt-3 text-sm">
      <h3 className="text-[11px] font-semibold tracking-wider text-muted uppercase">
        Suivi des annonces
      </h3>
      {isPending ? (
        <SkeletonGroup label="Chargement du suivi…" className="mt-2 space-y-2">
          <Skeleton className="h-5 w-2/3" />
          <Skeleton className="h-12 w-full" />
        </SkeletonGroup>
      ) : data ? (
        <div className="mt-1">
          <CoverageStatus status={data.status} />
          <CoverageFacts coverage={data} />
          <FollowCity coverage={data} />
        </div>
      ) : (
        <p className="mt-1 text-muted">Suivi indisponible pour le moment.</p>
      )}
    </section>
  )
}
