import { ExternalLink, LayoutGrid, X } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import type { ListingsBlock } from '../../api/chats'
import { Explorer } from '../listings/ExplorerPage'
import { explorerLink } from './links'

/**
 * The right half of the split view: the explorer, beside the conversation.
 * It opens on the assistant's picks (« 12 annonces choisies par
 * l'assistant »), and « Voir toutes les annonces » shows the whole search they
 * came from, with its chips, filters, sort and map. Its state is its own, not
 * the URL's: searching here never takes the conversation away.
 */
export function SplitPanel({ block, onClose }: { block: ListingsBlock; onClose: () => void }) {
  const [params, setParams] = useState(() => new URLSearchParams(explorerLink(block).split('?')[1]))
  const [picked, setPicked] = useState(true)
  const city = params.get('city')
  const query = params.toString()
  return (
    <aside aria-label="Annonces choisies" className="flex h-full min-w-0 flex-col bg-bg">
      <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
        <h2 className="flex min-w-0 items-center gap-2 text-sm font-semibold">
          <LayoutGrid size={15} aria-hidden className="shrink-0 text-muted" />
          <span className="truncate">{city ?? block.title}</span>
        </h2>
        <div className="flex items-center gap-1">
          <Link
            to={`/annonces${query ? `?${query}` : ''}`}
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
      <div className="flex-1 overflow-y-auto px-4 py-5 sm:px-6">
        <div className="mx-auto max-w-5xl">
          <Explorer
            params={params}
            onParams={setParams}
            selection={{ ids: block.listing_ids, picked, onPicked: setPicked }}
          />
        </div>
      </div>
    </aside>
  )
}
