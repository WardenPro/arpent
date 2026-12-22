import { ExternalLink, LayoutGrid, X } from 'lucide-react'
import { useState, type MouseEvent } from 'react'
import { Link } from 'react-router'
import type { ListingsBlock } from '../../api/chats'
import { listingsUrl } from '../../lib/nav'
import { Explorer } from '../listings/ExplorerPage'
import { ListingView } from '../listings/ListingPage'
import { ListingOpener, listingIdOf, useListingOrigin } from '../listings/opener'
import { blockParams } from './links'

/**
 * The right half of the split view: the explorer, beside the conversation.
 * It opens on the assistant's picks (« 12 annonces choisies par
 * l'assistant »), and « Voir toutes les annonces » shows the whole search they
 * came from, with its chips, filters, sort and map. Its state is its own, not
 * the URL's: searching here never takes the conversation away.
 *
 * Nor does opening an ad: it shows here, over the list, which keeps its place
 * for « ← Annonces ». A click meant for a new tab or a new window (Ctrl, Maj)
 * is the browser's.
 */
export function SplitPanel({ block, onClose }: { block: ListingsBlock; onClose: () => void }) {
  const [params, setParams] = useState(() => blockParams(block))
  const [picked, setPicked] = useState(true)
  const origin = useListingOrigin()
  const city = params.get('city')
  const [opened, setOpened] = useState<string | null>(null)
  const openHere = (e: MouseEvent) => {
    // React hands over the main button's clicks only.
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
    const href = (e.target as Element).closest('a')?.getAttribute('href')
    const id = href ? listingIdOf(href) : null
    if (id === null) return
    // Before the link's own handler: React Router then leaves the URL alone.
    e.preventDefault()
    setOpened(id)
  }
  return (
    <aside aria-label="Annonces choisies" className="flex h-full min-w-0 flex-col bg-bg">
      <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
        <h2 className="flex min-w-0 items-center gap-2 text-sm font-semibold">
          <LayoutGrid size={15} aria-hidden className="shrink-0 text-muted" />
          <span className="truncate">{city ?? block.title}</span>
        </h2>
        <div className="flex items-center gap-1">
          <Link
            to={
              opened !== null
                ? `/annonces/${encodeURIComponent(opened)}`
                : listingsUrl(params.toString())
            }
            state={origin}
            aria-label="Ouvrir en plein écran"
            className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
          >
            <ExternalLink size={15} />
          </Link>
          <button
            type="button"
            onClick={onClose}
            aria-label="Fermer le panneau"
            className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
          >
            <X size={15} />
          </button>
        </div>
      </header>
      <div className="relative min-h-0 flex-1">
        {/* Hidden, not unmounted, under an open ad: its search, its scroll and
            its map are as they were on the way back. */}
        <div
          onClickCapture={openHere}
          className={`absolute inset-0 overflow-y-auto px-4 py-5 sm:px-6 ${opened !== null ? 'invisible' : ''}`}
        >
          <div className="mx-auto max-w-5xl">
            <ListingOpener.Provider value={setOpened}>
              <Explorer
                params={params}
                onParams={setParams}
                selection={{ ids: block.listing_ids, picked, onPicked: setPicked }}
              />
            </ListingOpener.Provider>
          </div>
        </div>
        {opened !== null && (
          <div className="absolute inset-0 overflow-y-auto bg-bg">
            <ListingView key={opened} id={opened} onBack={() => setOpened(null)} />
          </div>
        )}
      </div>
    </aside>
  )
}
