import { ChevronDown, ChevronUp } from 'lucide-react'
import {
  memo,
  useCallback,
  useRef,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
import type { ListingCard } from '../../api/client'
import { describe, formatPrice, place } from '../../lib/format'
import { ListingCardView } from '../listings/ListingCardView'
import {
  LAST_RANK,
  countAds,
  depthOf,
  offsetOf,
  pill,
  widthOf,
  type DeckPilot,
  type Dir,
} from './deckPilot'
import type { FocusDeckState } from './useFocusDeck'

/**
 * The deck in « focus fixe »: the active ad always sits in the same frame, and
 * the others scroll around it like a rolodex. Its two neighbours on each side
 * show a readable band; ten more show a slice, thinner, narrower and darker
 * the farther they are; the rest wait hidden behind the last slice. Every card
 * is laid in the same grid cell, so the deck is as tall as its tallest card
 * and each card is stretched to it: the bands of the cards below line up.
 */
export function FocusDeck({
  deck,
  cards,
  at,
  id,
  label,
}: {
  deck: FocusDeckState
  cards: ListingCard[]
  at: number
  id: string
  label: string
}) {
  const { pilot, stage, layered } = deck
  const depth = depthOf(cards.length)
  const above = pill(at, depth)
  const below = pill(cards.length - 1 - at, depth)

  // A wheel over the deck moves the deck, not the page: React's wheel listener is passive.
  const attach = useCallback(
    (el: HTMLDivElement | null) => {
      stage.setDeck(el)
      if (!el) return
      const onWheel = (e: WheelEvent) => {
        if (e.ctrlKey) return // zooming the page
        e.preventDefault()
        const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1
        pilot.wheel(e.deltaY * unit)
      }
      el.addEventListener('wheel', onWheel, { passive: false })
      return () => {
        el.removeEventListener('wheel', onWheel)
        stage.setDeck(null)
      }
    },
    [pilot, stage],
  )

  return (
    <div
      id={id}
      ref={attach}
      role="group"
      aria-roledescription="carrousel"
      aria-label={label}
      tabIndex={0}
      onKeyDown={(e) => arrowDown(e, pilot)}
      onKeyUp={(e) => arrowUp(e, pilot)}
      style={{ paddingTop: depth, paddingBottom: depth }}
      className="deck mt-3 rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
    >
      {cards.map((card, k) => {
        const offset = k - at
        const x = Math.abs(offset)
        const on = offset === 0
        const price = formatPrice(card.price, card.kind)
        return (
          <div
            key={card.id}
            ref={(el) => stage.setCard(k, el)}
            data-offset={offset}
            aria-hidden={on ? undefined : true}
            onClick={on ? undefined : () => void pilot.jump(k)}
            className={`deck-card${on ? ' on' : ''}${x > 2 ? ' far' : ''}`}
            style={
              {
                translate: `0 ${Math.sign(offset) * offsetOf(x)}px`,
                scale: `${widthOf(x)} 1`,
                zIndex: on ? 2000 : 1000 - Math.abs(k - layered),
                '--d': Math.min(x, LAST_RANK),
              } as CSSProperties
            }
          >
            <div inert={!on} className="deck-face">
              <Face card={card} />
            </div>
            <div className="deck-skin">
              <p data-testid="strip-top" className="deck-strip deck-strip-top">
                <b>{price}</b>
                <span>{describe(card)}</span>
              </p>
              <p data-testid="strip-bottom" className="deck-strip deck-strip-bottom">
                <b>{price}</b>
                <span>{place(card)}</span>
              </p>
            </div>
          </div>
        )
      })}
      <p
        aria-hidden
        className="deck-pill top-0"
        style={{ translate: `-50% ${above.center - 10}px`, opacity: above.shown ? 1 : 0 }}
      >
        {`${countAds(at)} au-dessus`}
      </p>
      <p
        aria-hidden
        className="deck-pill bottom-0"
        style={{ translate: `-50% ${10 - below.center}px`, opacity: below.shown ? 1 : 0 }}
      >
        {`${countAds(cards.length - 1 - at)} en dessous`}
      </p>
      <div
        ref={(el) => stage.setFrame(el)}
        data-testid="deck-frame"
        className="deck-frame"
        style={{ top: depth, bottom: depth }}
      />
    </div>
  )
}

/** ↑ ↓ and where the deck is: « Annonce 6 / 7 », updated as each step starts. */
export function DeckArrows({
  deck,
  at,
  count,
  controls,
}: {
  deck: FocusDeckState
  at: number
  count: number
  controls: string
}) {
  return (
    <div className="mr-auto flex items-center gap-1">
      <ArrowButton pilot={deck.pilot} dir={-1} label="Annonce précédente" controls={controls}>
        <ChevronUp size={16} aria-hidden />
      </ArrowButton>
      <ArrowButton pilot={deck.pilot} dir={1} label="Annonce suivante" controls={controls}>
        <ChevronDown size={16} aria-hidden />
      </ArrowButton>
      <p className="ml-1.5 text-xs text-muted tabular-nums">
        <span aria-hidden>{`Annonce ${at + 1} / ${count}`}</span>
        <span aria-live="polite" className="sr-only">
          {`Annonce ${deck.settled + 1} sur ${count}`}
        </span>
      </p>
    </div>
  )
}

/**
 * A step as soon as the button goes down, not when it comes back up; held,
 * it repeats sooner and sooner. Enter and Space give one step each.
 */
function ArrowButton({
  pilot,
  dir,
  label,
  controls,
  children,
}: {
  pilot: DeckPilot
  dir: Dir
  label: string
  controls: string
  children: ReactNode
}) {
  // The click that follows a press was already played on the press.
  const pressed = useRef(false)
  const release = () => pilot.release()
  return (
    <button
      type="button"
      aria-label={label}
      aria-controls={controls}
      onPointerDown={(e) => {
        if (e.button !== 0) return
        pressed.current = true
        try {
          e.currentTarget.setPointerCapture(e.pointerId)
        } catch {
          // A pointer already gone, or no capture at all: the release comes anyway.
        }
        pilot.press(dir)
      }}
      onPointerUp={release}
      onPointerCancel={() => {
        pressed.current = false
        release()
      }}
      onLostPointerCapture={release}
      onClick={() => {
        if (pressed.current) pressed.current = false
        else pilot.request(dir)
      }}
      onKeyDown={(e) => arrowDown(e, pilot)}
      onKeyUp={(e) => arrowUp(e, pilot)}
      onContextMenu={(e) => e.preventDefault()}
      className="touch-manipulation rounded-md border border-line p-1.5 select-none hover:bg-panel-hover"
    >
      {children}
    </button>
  )
}

function arrowDown(e: KeyboardEvent, pilot: DeckPilot) {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
  e.preventDefault()
  pilot.key(e.key === 'ArrowDown' ? 1 : -1, e.repeat)
}

function arrowUp(e: KeyboardEvent, pilot: DeckPilot) {
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') pilot.keyUp()
}

/** The ad itself, untouched; only its wrapper changes as the deck moves. */
const Face = memo(ListingCardView)
