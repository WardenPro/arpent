import type { SearchFilters, SearchPage } from '../../api/client'
import { formatCount, formatPpsqm } from '../../lib/format'

/** The median of a search, and the sales it leaves out because they are not analysed yet. */
export function SelectionMedian({
  result,
  kind,
}: {
  result: SearchPage
  kind: SearchFilters['kind']
}) {
  const { median_ppsqm: median, unread_sales: unread } = result
  return (
    <>
      {median != null && (
        <p className="text-sm text-muted">Médiane de la sélection : {formatPpsqm(median, kind)}</p>
      )}
      {unread > 0 && (
        <p className="text-xs text-muted">
          {median != null
            ? `${formatCount(unread, 'vente pas encore analysée : elle n’est', 'ventes pas encore analysées : elles ne sont')} pas dans la médiane.`
            : `Pas encore de médiane : ${formatCount(unread, 'vente n’est', 'ventes ne sont')} pas encore ${unread > 1 ? 'analysées' : 'analysée'}.`}
        </p>
      )}
    </>
  )
}
