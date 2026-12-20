import { ChevronLeft, ChevronRight } from 'lucide-react'
import type { SearchPage } from '../../api/client'
import { pageItems } from '../../lib/pagination'

export function ResultLimit({ result }: { result?: SearchPage }) {
  if (result?.ranked_within == null || result.total <= result.ranked_within) return null
  return (
    <p className="text-xs text-muted">
      Tri calculé sur les {result.ranked_within} annonces les plus récentes de la sélection.
    </p>
  )
}

interface Props {
  page: number
  pages: number
  onPage: (page: number) => void
}

/** Numbered pages of the map view's column; the current one in the accent colour. */
export function Pagination({ page, pages, onPage }: Props) {
  if (pages <= 1) return null
  const arrow =
    'grid size-8 place-items-center rounded-full text-muted hover:bg-panel-hover hover:text-fg disabled:opacity-40 disabled:hover:bg-transparent'
  return (
    <nav aria-label="Pages de résultats" className="flex items-center justify-center gap-1 py-3">
      <button
        type="button"
        className={arrow}
        disabled={page <= 1}
        onClick={() => onPage(page - 1)}
        aria-label="Page précédente"
      >
        <ChevronLeft size={16} />
      </button>
      {pageItems(page, pages).map((item, i) =>
        item === 'gap' ? (
          <span key={`gap-${i}`} aria-hidden="true" className="px-1 text-sm text-muted">
            …
          </span>
        ) : (
          <button
            key={item}
            type="button"
            onClick={() => onPage(item)}
            aria-current={item === page ? 'page' : undefined}
            aria-label={`Page ${item}`}
            className={`min-w-8 rounded-full px-2 py-1 text-sm ${
              item === page
                ? 'bg-accent-strong font-semibold text-white'
                : 'text-fg hover:bg-panel-hover'
            }`}
          >
            {item}
          </button>
        ),
      )}
      <button
        type="button"
        className={arrow}
        disabled={page >= pages}
        onClick={() => onPage(page + 1)}
        aria-label="Page suivante"
      >
        <ChevronRight size={16} />
      </button>
    </nav>
  )
}
