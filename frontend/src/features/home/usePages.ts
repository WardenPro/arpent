import { useState } from 'react'

/** A long list `size` items at a time, so the page never grows. */
export function usePages<T>(items: T[], size: number) {
  const [wanted, setPage] = useState(0)
  const last = Math.max(0, Math.ceil(items.length / size) - 1)
  // The list may have shrunk since (a favourite removed on the last page).
  const page = Math.min(wanted, last)
  return { shown: items.slice(page * size, (page + 1) * size), page, last, setPage }
}
