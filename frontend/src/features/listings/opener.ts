import { createContext } from 'react'

/**
 * Where an ad opens. Null on a page: the ad's own page (`/annonces/:id`). The
 * split view sets it, to show the ad in its panel and keep the conversation.
 */
export const ListingOpener = createContext<((id: string) => void) | null>(null)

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
