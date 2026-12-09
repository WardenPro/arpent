import { Maximize2, X } from 'lucide-react'
import { Link } from 'react-router'
import { useListingCards, type ListingsBlock } from '../../api/chats'
import { formatCount } from '../../lib/format'
import { ListingCardView } from '../listings/ListingCardView'
import { explorerLink } from './links'

/** The right half of capture 1: the assistant's selection beside the chat. */
export function SplitPanel({ block, onClose }: { block: ListingsBlock; onClose: () => void }) {
  const cards = useListingCards(block.listing_ids)
  const link = explorerLink(block)
  return (
    <aside aria-label="Annonces choisies" className="flex h-full min-w-0 flex-col bg-bg">
      <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
        <h2 className="truncate text-sm font-semibold">{block.title}</h2>
        <div className="flex items-center gap-1">
          <Link
            to={link}
            aria-label="Ouvrir en plein écran"
            className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
          >
            <Maximize2 size={15} />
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
      <div className="flex items-center justify-between border-b border-line bg-panel px-4 py-2 text-xs">
        <span>
          {formatCount(block.listing_ids.length, 'annonce choisie', 'annonces choisies')} par
          l’assistant
        </span>
        <Link to={link} className="text-accent-fg hover:underline">
          Voir toutes les annonces
        </Link>
      </div>
      <div
        aria-busy={cards.isPending}
        className="grid flex-1 auto-rows-min grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-3 overflow-y-auto p-4"
      >
        {(cards.data ?? []).map((c) => (
          <ListingCardView key={c.id} card={c} />
        ))}
      </div>
    </aside>
  )
}
