import type { ListingsBlock } from '../../api/chats'

/** The explorer filters the assistant searched with. */
export function blockParams(block: ListingsBlock): URLSearchParams {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(block.filters ?? {})) {
    if (value !== null && value !== undefined && value !== '') params.set(key, String(value))
  }
  params.sort()
  return params
}

/** Which card a panel shows: the same picks, live or stored, are one card. */
export function blockKey(block: ListingsBlock): string {
  return `${block.title}\u0000${block.listing_ids.join(',')}`
}
