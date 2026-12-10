import { ChevronLeft, ChevronRight, Layers, List, PanelRight } from 'lucide-react'
import {
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type WheelEvent,
} from 'react'
import { Link } from 'react-router'
import { useListingCards, type ListingsBlock } from '../../api/chats'
import type { ListingCard } from '../../api/client'
import { describe, formatPrice, place } from '../../lib/format'
import { ListingCardSkeleton, ListingCardView } from '../listings/ListingCardView'
import { explorerLink } from './links'

/** Cards drawn behind the top one: enough to read as a deck, few enough to stay light. */
const BEHIND = 2
/**
 * How far each card behind sticks out below the top one, in px: the next one
 * shows a strip with its price and what it is, the one after only its edge.
 * The deck's bottom padding leaves room for the lowest still there.
 */
const PEEK = [0, 46, 56] as const
/** A horizontal swipe or trackpad scroll shorter than this is not a « next ». */
const SWIPE_PX = 50
const WHEEL_PX = 30
const WHEEL_PAUSE_MS = 450

/**
 * The ads the assistant chose, as a stacked deck: the best one on top (the
 * model orders them, `ui_tools.PRESENT_LISTINGS`), the next ones peeking
 * behind it. Arrows, ← →, a swipe or a horizontal scroll bring the next one
 * forward; the ones already seen slide out to the left and come back with ←.
 * « Tout afficher » lays the deck out as a plain list, every ad readable and
 * reachable at once (keyboard and screen readers included), « Empiler »
 * stacks it back where it was. Then the two ways out: the full search in the
 * explorer, or the selection on the right.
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
  const deck = cards.length > 1 && !spread
  const at = Math.min(index, Math.max(cards.length - 1, 0))
  const total = Math.max(block.total ?? 0, block.listing_ids.length)
  // Room below the top card for the lowest card still behind it, none after the last.
  const below = PEEK[Math.min(cards.length - 1 - at, BEHIND)] ?? 0
  const go = (step: number) => setIndex(Math.max(0, Math.min(cards.length - 1, at + step)))

  const listId = useId()

  const wheelAt = useRef(0)
  const onWheel = (e: WheelEvent) => {
    if (Math.abs(e.deltaX) < WHEEL_PX || Math.abs(e.deltaX) < Math.abs(e.deltaY)) return
    if (e.timeStamp - wheelAt.current < WHEEL_PAUSE_MS) return // one card per flick
    wheelAt.current = e.timeStamp
    go(e.deltaX > 0 ? 1 : -1)
  }
  const pressX = useRef<number | null>(null)
  const onPointerUp = (e: PointerEvent) => {
    const from = pressX.current
    pressX.current = null
    if (from === null || Math.abs(e.clientX - from) < SWIPE_PX) return
    go(e.clientX < from ? 1 : -1)
  }
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'ArrowRight') go(1)
    else if (e.key === 'ArrowLeft') go(-1)
    else return
    e.preventDefault()
  }

  return (
    <section
      aria-label={block.title}
      className="max-w-sm rounded-xl border border-line bg-panel p-3"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold">{block.title}</h2>
          <p className="text-xs text-muted">
            {block.subtitle || 'La plus proche de votre demande en premier'}
          </p>
          {deck && at === 0 && (
            <p className="mt-1 text-xs font-medium text-accent">Le meilleur choix</p>
          )}
        </div>
        {deck && (
          <p aria-live="polite" className="shrink-0 text-xs text-muted tabular-nums">
            <span className="sr-only">{`Annonce ${at + 1} sur ${cards.length}`}</span>
            <span aria-hidden>{`${at + 1} / ${cards.length}`}</span>
          </p>
        )}
      </div>

      {query.isPending ? (
        <div className="mt-3">
          <ListingCardSkeleton />
        </div>
      ) : spread ? (
        <ol
          id={listId}
          aria-label="Annonces choisies, la meilleure en premier"
          className="mt-3 grid gap-3"
        >
          {cards.map((card) => (
            <li key={card.id}>
              <ListingCardView card={card} />
            </li>
          ))}
        </ol>
      ) : (
        <div
          id={listId}
          role="group"
          aria-roledescription="carrousel"
          aria-label="Annonces choisies, la meilleure en premier"
          tabIndex={cards.length > 1 ? 0 : undefined}
          onKeyDown={onKeyDown}
          onWheel={onWheel}
          onPointerDown={(e) => (pressX.current = e.clientX)}
          onPointerUp={onPointerUp}
          onPointerCancel={() => (pressX.current = null)}
          style={{ paddingBottom: below ? below + 6 : 4 }}
          className="relative mt-3 grid touch-pan-y rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
          {cards.map((card, i) => (
            <DeckCard key={card.id} card={card} offset={i - at} />
          ))}
        </div>
      )}

      <div className={`${spread ? 'mt-3' : 'mt-1'} flex flex-wrap items-center gap-2`}>
        {deck && (
          <div className="mr-auto flex gap-1">
            <button
              type="button"
              onClick={() => go(-1)}
              disabled={at === 0}
              aria-label="Annonce précédente"
              className="rounded-md border border-line p-1.5 hover:bg-panel-hover disabled:opacity-40"
            >
              <ChevronLeft size={16} aria-hidden />
            </button>
            <button
              type="button"
              onClick={() => go(1)}
              disabled={at === cards.length - 1}
              aria-label="Annonce suivante"
              className="rounded-md border border-line p-1.5 hover:bg-panel-hover disabled:opacity-40"
            >
              <ChevronRight size={16} aria-hidden />
            </button>
          </div>
        )}
        {cards.length > 1 && (
          <button
            type="button"
            onClick={() => setSpread(!spread)}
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
          to={explorerLink(block)}
          className="rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover"
        >
          Voir les {total} annonces
        </Link>
        <button
          type="button"
          onClick={() => onOpenRight(opened ? null : block)}
          aria-pressed={opened}
          className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-panel-hover ${
            opened ? 'border-accent/60 text-accent-fg' : 'border-line'
          }`}
        >
          <PanelRight size={14} aria-hidden /> {opened ? 'Ouvert à droite' : 'Comparer'}
        </button>
      </div>
    </section>
  )
}

/**
 * One card of the deck, placed by its distance to the top card: 0 is on top,
 * 1 and 2 peek out below it, slightly tilted; a card already seen (< 0) has
 * slid out to the left. Only the top card is in the flow, so the deck is as
 * tall as it: the others are laid over the same cell (both lines named: an
 * absolute item's `auto` line is the padding edge) and cut to its height,
 * whatever their own, and stick out by `PEEK` alone. Only the top card can be
 * reached or read; the next one shows its price and kind in the strip that
 * sticks out, so one sees what comes before going there, and the photos of
 * those behind are already loading. The slide runs even when the system asks
 * for reduced motion (Windows does once its animation effects are off): it is
 * how one sees which way the deck went.
 */
function DeckCard({ card, offset }: { card: ListingCard; offset: number }) {
  const top = offset === 0
  const hidden = offset < 0 || offset > BEHIND
  const peek = PEEK[Math.min(Math.max(offset, 0), BEHIND)] ?? 0
  const transform =
    offset < 0
      ? 'translateX(-115%) rotate(-8deg)'
      : `translateY(${peek}px) scale(${1 - offset * 0.03}) rotate(${offset === 0 ? 0 : offset % 2 ? 1 : -1.5}deg)`
  return (
    <div
      aria-hidden={!top}
      inert={!top}
      style={{ transform, zIndex: 10 - Math.abs(offset) }}
      className={`[grid-area:1/1/2/2] origin-bottom transition-[transform,opacity] duration-500 ease-[cubic-bezier(.34,1.4,.64,1)] ${
        top ? 'relative' : 'absolute inset-0 overflow-hidden rounded-xl'
      } ${hidden ? 'pointer-events-none opacity-0' : 'opacity-100'}`}
    >
      <ListingCardView card={card} />
      {!top && (
        <div className="absolute inset-0 flex flex-col justify-end rounded-xl border border-line bg-panel-hover px-3 pb-2 shadow-lg">
          {offset === 1 && <Peek card={card} />}
        </div>
      )}
    </div>
  )
}

/** The next ad, in the strip it shows below the top card: price, then kind and town. */
function Peek({ card }: { card: ListingCard }) {
  return (
    <div data-testid="deck-peek" className="min-w-0 text-xs leading-4">
      <p className="truncate">
        <span className="font-semibold">{formatPrice(card.price, card.kind)}</span>
        <span className="text-muted">{` · ${describe(card)}`}</span>
      </p>
      <p className="truncate text-muted">{place(card)}</p>
    </div>
  )
}
