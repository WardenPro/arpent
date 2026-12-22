import { ChevronLeft, ChevronRight } from 'lucide-react'

const ARROW =
  // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
  'grid size-9 place-items-center rounded-full border border-line hover:bg-panel-hover disabled:cursor-not-allowed disabled:opacity-40'

/** « ‹ › » of a block; nothing when everything already shows. */
export function Pager({
  what,
  page,
  last,
  setPage,
}: {
  what: string
  page: number
  last: number
  setPage: (page: number) => void
}) {
  if (last === 0) return null
  return (
    <div className="home-pager ml-auto flex shrink-0 gap-2">
      <button
        type="button"
        aria-label={`${what} : précédents`}
        disabled={page === 0}
        onClick={() => setPage(page - 1)}
        className={ARROW}
      >
        <ChevronLeft size={18} />
      </button>
      <button
        type="button"
        aria-label={`${what} : suivants`}
        disabled={page === last}
        onClick={() => setPage(page + 1)}
        className={ARROW}
      >
        <ChevronRight size={18} />
      </button>
    </div>
  )
}
