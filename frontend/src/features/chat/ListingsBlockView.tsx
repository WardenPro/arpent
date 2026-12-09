import { PanelRight } from 'lucide-react'
import { Link } from 'react-router'
import { useListingCards, type ListingsBlock } from '../../api/chats'
import type { ListingCard } from '../../api/client'
import { describe, formatPrice, opportunity, place } from '../../lib/format'
import { ListingCardView } from '../listings/ListingCardView'
import { explorerLink } from './links'

/**
 * « Annonces à Paris — La plus proche de votre demande » (capture 1): the
 * best match as a full card, « Les suivantes » as compact rows, and the two
 * ways out — the full search in the explorer, or the selection on the right.
 */
export function ListingsBlockView({
  block,
  onOpenRight,
}: {
  block: ListingsBlock
  onOpenRight: (block: ListingsBlock) => void
}) {
  const cards = useListingCards(block.listing_ids).data ?? []
  const [first, ...rest] = cards
  const total = Math.max(block.total ?? 0, block.listing_ids.length)
  return (
    <section
      aria-label={block.title}
      className="max-w-sm rounded-xl border border-line bg-panel p-3"
    >
      <h2 className="text-sm font-semibold">{block.title}</h2>
      <p className="text-xs text-muted">{block.subtitle || 'La plus proche de votre demande'}</p>
      <div className="mt-3">{first && <ListingCardView card={first} />}</div>
      {rest.length > 0 && (
        <>
          <p className="mt-3 text-xs text-muted">Les suivantes</p>
          <ul className="mt-1 divide-y divide-line">
            {rest.map((c) => (
              <CompactRow key={c.id} card={c} />
            ))}
          </ul>
        </>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <Link
          to={explorerLink(block)}
          className="rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover"
        >
          Voir les {total} annonces
        </Link>
        <button
          type="button"
          onClick={() => onOpenRight(block)}
          className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover"
        >
          <PanelRight size={14} aria-hidden /> Ouvrir à droite
        </button>
      </div>
    </section>
  )
}

function CompactRow({ card }: { card: ListingCard }) {
  const deal = card.kind === 'for_sale' ? opportunity(card.market?.decote_pct) : null
  return (
    <li className="flex items-baseline justify-between gap-3 py-1.5 text-sm">
      <Link
        to={`/annonces/${encodeURIComponent(card.id)}`}
        className="min-w-0 truncate hover:underline"
      >
        {describe(card)} <span className="text-muted">· {place(card)}</span>
      </Link>
      <span className="shrink-0 text-right">
        {formatPrice(card.price, card.kind)}
        {deal && <span className="block text-xs text-success-fg">{deal}</span>}
      </span>
    </li>
  )
}
