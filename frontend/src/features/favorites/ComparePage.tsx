import { ArrowLeft } from 'lucide-react'
import { Link, useLocation, useSearchParams } from 'react-router'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { MAX_COMPARED, MIN_COMPARED, readIds } from '../../lib/comparison'
import { formatCount } from '../../lib/format'
import { FAVORITES_PAGE } from '../../lib/nav'
import type { ListingOrigin } from '../listings/opener'
import { ComparisonTable } from './ComparisonTable'
import { useCompared } from './useCompared'

/**
 * `/favoris/comparer?biens=a,b` — two to four ads side by side: favourites,
 * chosen on their page, or the ads the assistant compared in a conversation.
 * The address names them, so the comparison can be kept, reopened or shared
 * between one's own devices.
 */
export function ComparePage() {
  const [params] = useSearchParams()
  const chat = (useLocation().state as ListingOrigin | null)?.chat
  const { ads, left, isPending, isError } = useCompared(readIds(params.get('biens')))
  const ids = ads.map((a) => a.card.id)
  const kept = ads.flatMap((a) => a.favorite?.id ?? [])

  return (
    <div className="workspace-page">
      <Link
        to={
          chat
            ? `/chat/${chat}`
            : kept.length > 0
              ? `${FAVORITES_PAGE}?choix=${kept.join(',')}`
              : FAVORITES_PAGE
        }
        className="-my-2 mb-2 inline-flex items-center gap-1 py-2 text-sm text-muted hover:text-fg"
      >
        <ArrowLeft size={15} aria-hidden /> {chat ? 'Retour à la conversation' : 'Favoris'}
      </Link>
      <h1 className="text-2xl font-semibold tracking-tight">Comparer</h1>
      {isPending ? (
        <SkeletonGroup label="Chargement de la comparaison…" className="mt-5 space-y-3">
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-64 w-full" />
        </SkeletonGroup>
      ) : isError ? (
        <p role="alert" className="mt-5 text-sm">
          Les biens ne se chargent pas.
        </p>
      ) : (
        <>
          {left > 0 && (
            <p role="status" className="mt-3 text-sm text-accent-fg">
              {formatCount(left, 'bien laissé', 'biens laissés')} de côté : on compare des annonces
              encore connues du site, ventes entre elles ou locations entre elles, {MAX_COMPARED} au
              plus.
            </p>
          )}
          {ads.length < MIN_COMPARED ? (
            <p className="mt-5 text-sm text-muted">
              Choisissez au moins deux biens dans vos favoris pour les comparer.
            </p>
          ) : (
            <div className="mt-5">
              {/* Its own state per set of ads: nothing of one comparison shows in another. */}
              <ComparisonTable key={ids.join()} ads={ads} removable />
            </div>
          )}
        </>
      )}
    </div>
  )
}
