import { useEffect, useLayoutEffect, useState } from 'react'
import { flushSync } from 'react-dom'
import { DeckPilot, fadeMs, isFast, shownOf, type DeckMoves, type Dir } from './deckPilot'

const EASE = 'cubic-bezier(.32, .72, 0, 1)'
/** The corners of a listing card (`rounded-xl`), which the frame and the unfolding follow. */
const RADIUS = 12

/**
 * What the pilot moves: the deck's DOM, which `FocusDeck` hands over through
 * its refs, and the React state that places the cards.
 */
export class DeckStage implements DeckMoves {
  private deck: HTMLElement | null = null
  private frame: HTMLElement | null = null
  private readonly cards: (HTMLElement | null)[] = []
  private readonly show: (at: number) => void
  private readonly layer: (at: number) => void
  readonly settle: (at: number) => void

  constructor(
    show: (at: number) => void,
    layer: (at: number) => void,
    settle: (at: number) => void,
  ) {
    this.show = show
    this.layer = layer
    this.settle = settle
  }

  setDeck(el: HTMLElement | null) {
    this.deck = el
  }

  setFrame(el: HTMLElement | null) {
    this.frame = el
  }

  setCard(k: number, el: HTMLElement | null) {
    this.cards[k] = el
  }

  now() {
    return performance.now()
  }

  async go(from: number, to: number, ms: number) {
    const card = this.cards[to] ?? null
    const dir: Dir = to > from ? 1 : -1
    // The card leaves from exactly what showed of it: its band, or its slice.
    const hidden = card ? card.offsetHeight - shownOf(Math.abs(to - from)) : 0
    const scale = card ? getComputedStyle(card).scale : ''
    this.deck?.style.setProperty('--deck-step', `${Math.round(ms)}ms`)
    this.deck?.style.setProperty('--deck-fade', `${Math.round(fadeMs(ms))}ms`)
    // Every card takes its new place at once; CSS transitions slide them there.
    flushSync(() => this.show(to))
    await unfold(card, { top: dir > 0 ? hidden : 0, bottom: dir < 0 ? hidden : 0, scale, dir, ms })
    // The stacking order changes only now: mid-step, a card would flash in front of another.
    this.layer(to)
  }

  async bounce(dir: Dir, at: number) {
    await Promise.all([bounce(this.cards[at] ?? null, dir), bounce(this.frame, dir)])
  }

  hurry(ms: number) {
    hurry(this.deck, ms)
  }
}

/**
 * The pilot of the deck and its stage. Lives with the block, so that
 * « Tout afficher » then « Empiler » finds the deck where it was.
 */
export function useFocusDeck(at: number, count: number, setAt: (k: number) => void) {
  /** The card the stacking order is centred on: it follows the active one once a step is over. */
  const [layered, setLayered] = useState(at)
  /** Where the deck stopped, for screen readers: not every card it ran past. */
  const [settled, setSettled] = useState(at)
  const [stage] = useState(() => new DeckStage(setAt, setLayered, setSettled))
  const [pilot] = useState(() => new DeckPilot(at, count, stage))
  useLayoutEffect(() => pilot.resize(count), [pilot, count])
  useEffect(() => () => pilot.dispose(), [pilot])
  return { pilot, stage, layered, settled }
}

export type FocusDeckState = ReturnType<typeof useFocusDeck>

const done = (a: Animation) =>
  a.finished.then(
    () => undefined,
    () => undefined, // cancelled: nothing waits on it
  )

function inset(top: number, bottom: number) {
  return `inset(${top}px 0px ${bottom}px 0px round ${RADIUS}px)`
}

/**
 * The new active card opens from the part of it that showed to its full
 * height while it slides into the frame (a CSS transition, same length, same
 * curve), so its edge moves at one steady pace; then its photo settles and
 * its text comes in, one line after the other, the way the deck went.
 */
function unfold(
  card: HTMLElement | null,
  {
    top,
    bottom,
    scale,
    dir,
    ms,
  }: { top: number; bottom: number; scale: string; dir: Dir; ms: number },
): Promise<void> {
  if (!card || typeof card.animate !== 'function') return Promise.resolve()
  const open = card.animate(
    [
      { clipPath: inset(top, bottom), scale: scale || 'none', easing: EASE },
      { clipPath: inset(0, 0), scale: '1' },
    ],
    { duration: ms },
  )
  if (!isFast(ms)) {
    card.querySelector('[data-part="photo"] > :first-child')?.animate(
      [
        { scale: '1.25', opacity: 0 },
        { scale: '1', opacity: 1 },
      ],
      {
        duration: ms * 1.3,
        easing: EASE,
        fill: 'backwards',
      },
    )
    card.querySelectorAll('[data-part="body"] > *').forEach((line, n) =>
      line.animate(
        [
          { opacity: 0, translate: `0 ${dir * 12}px` },
          { opacity: 1, translate: '0 0' },
        ],
        { duration: ms, delay: ms * (0.14 + n * 0.09), easing: EASE, fill: 'backwards' },
      ),
    )
  }
  return done(open)
}

/** Nothing further that way: the card and its frame nudge 7 px and come back. */
function bounce(el: HTMLElement | null, dir: Dir): Promise<void> {
  if (!el || typeof el.animate !== 'function') return Promise.resolve()
  return done(
    el.animate(
      [{ transform: 'none' }, { transform: `translateY(${dir * 7}px)` }, { transform: 'none' }],
      { duration: 300, easing: 'ease-out' },
    ),
  )
}

/**
 * A request during a step: everything still moving in the deck (slides,
 * unfolding, fades, CSS transitions included) speeds up to end within the new
 * tempo, instead of finishing a slow step first.
 */
function hurry(deck: HTMLElement | null, ms: number) {
  if (!deck || typeof deck.getAnimations !== 'function') return
  for (const a of deck.getAnimations({ subtree: true })) {
    const time = a.currentTime
    if (a.playState !== 'running' || typeof time !== 'number') continue
    const end = a.effect?.getComputedTiming().endTime
    if (typeof end !== 'number') continue
    const left = (end - time) / a.playbackRate
    if (left > ms) a.updatePlaybackRate((a.playbackRate * left) / ms)
  }
}
