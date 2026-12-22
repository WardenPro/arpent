import { useState } from 'react'

/** A long list `size` items at a time, so the page never grows. */
export function usePages<T>(items: T[], size: number) {
  const [wanted, setPage] = useState(0)
  // An empty list may come with a size of 0: it still is one page.
  const last = Math.max(0, Math.ceil(items.length / Math.max(size, 1)) - 1)
  // The list may have shrunk since (a favourite removed on the last page).
  const page = Math.min(wanted, last)
  // The last page goes back far enough to be a full one.
  const from = Math.max(0, Math.min(page * size, items.length - size))
  return { shown: items.slice(from, from + size), page, last, setPage }
}
