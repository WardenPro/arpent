import { Layers, List, PanelRight } from 'lucide-react'
import { useId, useState } from 'react'
import { Link } from 'react-router'
import { useListingCards, type ListingsBlock } from '../../api/chats'
import { listingsUrl } from '../../lib/nav'
import { ListingCardSkeleton, ListingCardView } from '../listings/ListingCardView'
import { DeckArrows, FocusDeck } from './FocusDeck'
import { blockParams } from './links'
import { useFocusDeck } from './useFocusDeck'

const LABEL = 'Annonces choisies, la meilleure en premier'

/**
 * The ads the assistant chose, as a deck in « focus fixe »: the best one in
 * the frame (the model orders them, `ui_tools.PRESENT_LISTINGS`), the others
 * scrolling around it (`FocusDeck`). ↑ ↓, the arrow keys, the wheel or a
 * click on a band bring another one into the frame. « Tout afficher » lays
 * the deck out as a plain list, every ad readable and reachable at once
 * (keyboard and screen readers included), « Empiler » stacks it back where it
 * was. Then the two ways out: the full search in the explorer, or the
 * selection on the right.
 */
export function ListingsBlockView({
  block,
  onOpenRight,
  opened = false,
}: {
  block: ListingsBlock
  onOpenRight: (block: ListingsBlock | null) => void
  /** Shown on the right right now: the button says so, and closes it. */
  opened?: boolean
}) {
  const query = useListingCards(block.listing_ids)
  const cards = query.data ?? []
  const [index, setIndex] = useState(0)
  const [spread, setSpread] = useState(false)
  const at = Math.min(index, Math.max(cards.length - 1, 0))
  const deck = useFocusDeck(at, cards.length, setIndex)
  const stacked = cards.length > 1 && !spread
  const listId = useId()

  return (
    // A group, not a region: a conversation has several, and each would be the same landmark.
    <div
      role="group"
      aria-label={block.title}
      className="max-w-sm rounded-xl border border-line bg-panel p-3"
    >
      <h2 className="text-sm font-semibold">{block.title}</h2>
      <p className="text-xs text-muted">
        {block.subtitle || 'La plus proche de votre demande en premier'}
      </p>
      {/* The line stays once the deck moves on, empty: the frame must not move up. */}
      {stacked && (
        <p className="mt-1 text-xs font-medium text-accent-fg">
          {at === 0 ? 'Le meilleur choix' : ' '}
        </p>
      )}

      {query.isPending ? (
        <div className="mt-3">
          <ListingCardSkeleton />
        </div>
      ) : spread ? (
        <ol id={listId} aria-label={LABEL} className="mt-3 grid gap-3">
          {cards.map((card) => (
            <li key={card.id}>
              <ListingCardView card={card} />
            </li>
          ))}
        </ol>
      ) : stacked ? (
        <FocusDeck deck={deck} cards={cards} at={at} id={listId} label={LABEL} />
      ) : (
        cards.map((card) => (
          <div key={card.id} className="mt-3">
            <ListingCardView card={card} />
          </div>
        ))
      )}

      <div className={`${spread ? 'mt-3' : 'mt-1'} flex flex-wrap items-center gap-2`}>
        {stacked && <DeckArrows deck={deck} at={at} count={cards.length} controls={listId} />}
        {cards.length > 1 && (
          <button
            type="button"
            onClick={() => {
              deck.pilot.dispose()
              setSpread(!spread)
            }}
            aria-expanded={spread}
            aria-controls={listId}
            className={`inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover ${spread ? 'mr-auto' : ''}`}
          >
            {spread ? (
              <>
                <Layers size={14} aria-hidden /> Empiler
              </>
            ) : (
              <>
                <List size={14} aria-hidden /> Tout afficher
              </>
            )}
          </button>
        )}
        <Link
          to={listingsUrl(blockParams(block).toString())}
          className="rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover"
        >
          Voir tous les résultats
        </Link>
        <button
          type="button"
          onClick={() => onOpenRight(opened ? null : block)}
          aria-pressed={opened}
          className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-panel-hover ${
            opened ? 'border-accent/60 text-accent-fg' : 'border-line'
          }`}
        >
          <PanelRight size={14} aria-hidden /> {opened ? 'Ouvert à droite' : 'Ouvrir à droite'}
        </button>
      </div>
    </div>
  )
}
