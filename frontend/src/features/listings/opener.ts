import { createContext, useContext } from 'react'

/**
 * Where an ad opens. Null on a page: the ad's own page (`/annonces/:id`). The
 * split view sets it, to show the ad in its panel and keep the conversation.
 */
export const ListingOpener = createContext<((id: string) => void) | null>(null)

/** The conversation the ads were found in, set by the chat page and by an ad opened from it; null elsewhere. */
export const ListingChat = createContext<string | null>(null)

/** What a link to an ad's page hands it, for its way back. */
export interface ListingOrigin {
  chat: string
}

/** The `state` of a link to an ad: the conversation it is in, nothing outside one. */
export function useListingOrigin(): ListingOrigin | undefined {
  const chat = useContext(ListingChat)
  return chat === null ? undefined : { chat }
}

/** The ad an in-app link opens (« /annonces/a1 » → « a1 »), or null for any other link. */
export function listingIdOf(href: string): string | null {
  const id = /^\/annonces\/([^/?#]+)$/.exec(href)?.[1]
  if (id === undefined) return null
  try {
    return decodeURIComponent(id)
  } catch {
    return null
  }
}
