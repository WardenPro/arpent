import { Columns3 } from 'lucide-react'
import { Link } from 'react-router'
import type { ComparisonBlock } from '../../api/chats'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { compareUrl, MIN_COMPARED } from '../../lib/comparison'
import { formatCount } from '../../lib/format'
import { ComparisonTable } from '../favorites/ComparisonTable'
import { useCompared } from '../favorites/useCompared'
import { useListingOrigin } from '../listings/opener'

/**
 * The ads the assistant set side by side (`assistant/comparison.py`): the table
 * of the comparison page, with today's figures. The block only names the ads:
 * one that left the site since is said to be missing.
 */
export function ComparisonBlockView({ block }: { block: ComparisonBlock }) {
  const { ads, left, isPending, isError, retry } = useCompared(block.listing_ids)
  const origin = useListingOrigin()
  const ids = ads.map((a) => a.card.id)
  const count = block.listing_ids.length
  return (
    <div className="flex flex-col gap-3">
      <h2 className="text-sm font-semibold">
        {block.kind === 'for_rent' ? `${count} locations comparées` : `${count} ventes comparées`}
      </h2>
      {isPending ? (
        <SkeletonGroup label="Chargement du comparatif…" className="space-y-3">
          <Skeleton className="h-32 w-full" />
          <Skeleton className="h-64 w-full" />
        </SkeletonGroup>
      ) : isError ? (
        <p role="alert" className="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
          Le comparatif ne se charge pas.
          <button type="button" onClick={retry} className={BUTTON}>
            Réessayer
          </button>
        </p>
      ) : (
        <>
          {left > 0 && (
            <p role="status" className="text-sm text-accent-fg">
              {formatCount(left, 'annonce n’est plus', 'annonces ne sont plus')} sur le site
              {ads.length < MIN_COMPARED && ' : il n’y a plus rien à comparer'}.
            </p>
          )}
          {ads.length >= MIN_COMPARED && (
            <>
              <ComparisonTable key={ids.join()} ads={ads} />
              <Link
                to={compareUrl(ids)}
                state={origin}
                // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
                className={`${BUTTON} w-fit`}
              >
                <Columns3 size={14} aria-hidden /> Ouvrir la comparaison
              </Link>
            </>
          )}
        </>
      )}
    </div>
  )
}

const BUTTON =
  // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
  'inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover'
