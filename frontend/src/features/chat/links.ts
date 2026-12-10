import type { ListingsBlock } from '../../api/chats'

/** The explorer URL for the filters the assistant searched with. */
export function explorerLink(block: ListingsBlock): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(block.filters ?? {})) {
    if (value !== null && value !== undefined && value !== '') params.set(key, String(value))
  }
  params.sort()
  const query = params.toString()
  return `/annonces${query ? `?${query}` : ''}`
}

/** Which card a panel shows: the same picks, live or stored, are one card. */
export function blockKey(block: ListingsBlock): string {
  return `${block.title}\u0000${block.listing_ids.join(',')}`
}
