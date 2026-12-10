import { useState } from 'react'

/** Lists open on their first three rows; « Voir plus » unrolls the rest. */
export const ROWS_SHOWN = 3

/** The rows to draw and, past `ROWS_SHOWN`, the « Voir plus / Voir moins » row that toggles the rest. */
export function useUnroll<T>(items: T[], first = ROWS_SHOWN) {
  const [all, setAll] = useState(false)
  const shown = all ? items : items.slice(0, first)
  const toggle =
    items.length > first ? (
      <li>
        <button
          type="button"
          aria-expanded={all}
          onClick={() => setAll(!all)}
          className="px-2 py-1 text-xs text-muted hover:text-fg"
        >
          {all ? 'Voir moins' : 'Voir plus'}
        </button>
      </li>
    ) : null
  return { shown, toggle }
}
