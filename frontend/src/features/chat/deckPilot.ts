/**
 * The « focus fixe » deck of the chat, without the DOM: where each card sits,
 * how long a step lasts, and which requests (buttons, keys, wheel, a click on
 * a band) turn into steps. `FocusDeck.tsx` draws and animates; this decides.
 */

export type Dir = 1 | -1

/** Each readable band: the summary strip of a neighbour, two on each side. */
export const BAND_PX = 26
/** Past the bands, ten cards show only a slice, thinner and thinner. */
export const SLICES_PX = [10, 8, 6, 5, 4, 3, 3, 2, 2, 2] as const
/** OFFSETS[x]: how far the card x steps away sits from the active one. */
const OFFSETS = SLICES_PX.reduce<number[]>(
  (at, slice) => [...at, (at.at(-1) ?? 0) + slice],
  [0, BAND_PX, 2 * BAND_PX],
)
/** Beyond this rank, cards wait hidden behind the last slice. */
export const LAST_RANK = OFFSETS.length - 1

export function offsetOf(x: number): number {
  return OFFSETS[Math.min(x, LAST_RANK)] ?? 0
}

/** How much of the card x steps away shows: where it unfolds from. */
export function shownOf(x: number): number {
  return offsetOf(x) - offsetOf(x - 1)
}

/** How wide the card x steps away is drawn: the bands 96 %, then 1.1 % less per slice. */
export function widthOf(x: number): number {
  if (x === 0) return 1
  const slices = Math.max(0, Math.min(x, LAST_RANK) - 2)
  return Math.round((0.96 - slices * 0.011) * 1000) / 1000
}

/** Room above and below the active card: as deep as the longest side of `count` ads can go. */
export function depthOf(count: number): number {
  return offsetOf(Math.max(count - 1, 0))
}

export function countAds(n: number): string {
  return `${n} annonce${n > 1 ? 's' : ''}`
}

/**
 * The counter of the `n` ads on one side, centred on their slices: `center`
 * is its distance to the deck's edge on that side. Under five ads the slices
 * are too thin to carry it.
 */
export function pill(n: number, depth: number): { shown: boolean; center: number } {
  const zone = offsetOf(n) - offsetOf(Math.min(n, 2))
  return { shown: n >= 5, center: depth - offsetOf(n) + zone / 2 }
}

/** A lone step, and the longest one. */
export const SLOW_MS = 520
/** The shortest step, when requests come very fast. */
export const QUICK_MS = 110
/** Under this, a step drops the photo zoom and the text cascade. */
export const FAST_MS = 260
/** Past this gap, a request starts a new run at the slow pace. */
const ALONE_MS = 650
const MAX_AHEAD = 3
const HOLD_FIRST_MS = 380
const HOLD_MIN_MS = 80
const WHEEL_STEP_PX = 40
const WHEEL_IDLE_MS = 150

/** The mean gap between close requests (half the old value, half the last gap); 0 when alone. */
export function nextPace(pace: number, gap: number): number {
  if (gap > ALONE_MS) return 0
  // Two requests in the same millisecond are as close as can be, not alone.
  const close = Math.max(gap, 1)
  return pace ? pace * 0.5 + close * 0.5 : close
}

/**
 * A step ends just before the next request is due: 85 % of the pace, between
 * 110 and 520 ms, and 30 % shorter while two or more steps still wait.
 */
export function stepMs(pace: number, waiting = 0): number {
  const ms = pace ? Math.max(QUICK_MS, Math.min(SLOW_MS, pace * 0.85)) : SLOW_MS
  return waiting >= 2 ? Math.max(QUICK_MS, ms * 0.7) : ms
}

/** Colour fades: 80 % of the step, 350 ms at most. */
export function fadeMs(step: number): number {
  return Math.min(350, step * 0.8)
}

export function isFast(step: number): boolean {
  return step < FAST_MS
}

/** Few steps ahead, so the deck stops almost when the requests stop; a turn back drops them. */
export function enqueue(queue: number, dir: Dir): number {
  const kept = queue && Math.sign(queue) !== dir ? 0 : queue
  return Math.max(-MAX_AHEAD, Math.min(MAX_AHEAD, kept + dir))
}

export interface DeckMoves {
  now(): number
  /** Brings the card `to` into the frame in `ms`; resolves once it is there. */
  go(from: number, to: number, ms: number): Promise<void>
  /** The small bounce of the card `at`, at either end of the deck. */
  bounce(dir: Dir, at: number): Promise<void>
  /** Speeds up what is moving so that it ends within `ms`. */
  hurry(ms: number): void
  /** The deck stopped on `at`. */
  settle(at: number): void
}

type Timer = ReturnType<typeof setTimeout>

/**
 * Turns requests into steps, one at a time. Requests arriving close together
 * set a faster pace, and one arriving mid-step hurries it; at most three
 * steps wait, so the deck stops nearly as soon as the requests do.
 */
export class DeckPilot {
  at: number
  private count: number
  private readonly moves: DeckMoves
  private queue = 0
  private busy = false
  private pace = 0
  private lastAt = -Infinity
  private run = 0
  private holdTimer: Timer | undefined
  private repeated = false
  private keyRepeated = false
  private wheelSum = 0
  private wheelTimer: Timer | undefined

  constructor(at: number, count: number, moves: DeckMoves) {
    this.at = at
    this.count = count
    this.moves = moves
  }

  resize(count: number) {
    this.count = count
    this.at = Math.max(0, Math.min(this.at, count - 1))
  }

  request(dir: Dir) {
    const now = this.moves.now()
    this.pace = nextPace(this.pace, now - this.lastAt)
    this.lastAt = now
    this.queue = enqueue(this.queue, dir)
    if (this.busy) this.moves.hurry(stepMs(this.pace))
    void this.pump()
  }

  /** A button pressed: one step now, then repeats sooner and sooner while it is held. */
  press(dir: Dir) {
    clearTimeout(this.holdTimer)
    this.request(dir)
    let wait = HOLD_FIRST_MS
    const again = () => {
      this.repeated = true
      this.request(dir)
      wait = Math.max(HOLD_MIN_MS, wait * 0.8)
      this.holdTimer = setTimeout(again, wait)
    }
    this.holdTimer = setTimeout(again, wait)
  }

  /** Let go: the step under way ends there. Plain clicks keep every step they asked for. */
  release() {
    clearTimeout(this.holdTimer)
    if (this.repeated) this.queue = 0
    this.repeated = false
  }

  /** An arrow key; a held one repeats at the keyboard's rate and stops like a held button. */
  key(dir: Dir, repeat: boolean) {
    if (repeat) this.keyRepeated = true
    this.request(dir)
  }

  keyUp() {
    if (!this.keyRepeated) return
    this.keyRepeated = false
    this.queue = 0
  }

  /** One step per 40 px scrolled; a pause of 150 ms starts the count again. */
  wheel(dy: number) {
    this.wheelSum += dy
    clearTimeout(this.wheelTimer)
    this.wheelTimer = setTimeout(() => (this.wheelSum = 0), WHEEL_IDLE_MS)
    if (Math.abs(this.wheelSum) < WHEEL_STEP_PX) return
    this.request(this.wheelSum > 0 ? 1 : -1)
    this.wheelSum = 0
  }

  /** Straight to the card `to`, in one step at the normal pace; not while a step plays. */
  async jump(to: number) {
    if (this.busy || to === this.at || to < 0 || to >= this.count) return
    this.busy = true
    const run = this.run
    const from = this.at
    this.at = to
    await this.moves.go(from, to, SLOW_MS)
    if (run !== this.run) return
    this.busy = false
    void this.pump() // what was asked meanwhile, or where the deck stopped
  }

  /** Drops what is pending: the deck is gone, or laid out as a list. It stops where it is. */
  dispose() {
    if (this.busy) this.moves.settle(this.at)
    this.run++
    this.queue = 0
    this.busy = false
    this.repeated = false
    this.keyRepeated = false
    this.wheelSum = 0
    clearTimeout(this.holdTimer)
    clearTimeout(this.wheelTimer)
  }

  private async pump() {
    if (this.busy) return
    this.busy = true
    const run = this.run
    while (this.queue !== 0) {
      const dir: Dir = this.queue > 0 ? 1 : -1
      this.queue -= dir
      const moved = await this.step(dir, stepMs(this.pace, Math.abs(this.queue)))
      if (run !== this.run) return
      if (!moved) this.queue = 0
    }
    this.busy = false
    this.moves.settle(this.at)
  }

  private async step(dir: Dir, ms: number): Promise<boolean> {
    const from = this.at
    const to = from + dir
    if (to < 0 || to >= this.count) {
      await this.moves.bounce(dir, from)
      return false
    }
    this.at = to
    await this.moves.go(from, to, ms)
    return true
  }
}
