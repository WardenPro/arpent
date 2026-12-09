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
