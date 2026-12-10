import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  DeckPilot,
  countAds,
  depthOf,
  enqueue,
  fadeMs,
  isFast,
  nextPace,
  offsetOf,
  pill,
  shownOf,
  stepMs,
  widthOf,
  type Dir,
} from './deckPilot'

describe('deck geometry', () => {
  it('shows two readable bands, then ten slices thinner and thinner, the rest hidden', () => {
    const offsets = Array.from({ length: 15 }, (_, x) => offsetOf(x))
    expect(offsets).toEqual([0, 26, 52, 62, 70, 76, 81, 85, 88, 91, 93, 95, 97, 97, 97])
    expect([1, 2, 3, 4, 12, 13].map(shownOf)).toEqual([26, 26, 10, 8, 2, 0])
  })

  it('draws the bands 4 % narrower, then each slice 1.1 % narrower than the one before', () => {
    expect([0, 1, 2, 3, 4, 12, 13, 40].map(widthOf)).toEqual([
      1, 0.96, 0.96, 0.949, 0.938, 0.85, 0.85, 0.85,
    ])
  })

  it('keeps the active card as deep as its longest side can go', () => {
    expect(depthOf(105)).toBe(97)
    expect(depthOf(13)).toBe(97)
    expect(depthOf(7)).toBe(81)
    expect(depthOf(3)).toBe(52)
    expect(depthOf(1)).toBe(0)
    expect(depthOf(0)).toBe(0)
  })

  it('centres a counter on its slices, from five ads on that side', () => {
    expect(pill(104, 97)).toEqual({ shown: true, center: 22.5 })
    expect(pill(5, 97)).toEqual({ shown: true, center: 33 })
    expect(pill(4, 97).shown).toBe(false)
    expect(pill(0, 52).shown).toBe(false)
    expect(countAds(1)).toBe('1 annonce')
    expect(countAds(73)).toBe('73 annonces')
  })
})

describe('deck tempo', () => {
  it('takes 520 ms for a lone request and follows the rhythm of close ones', () => {
    expect(nextPace(0, Infinity)).toBe(0)
    expect(nextPace(0, 700)).toBe(0)
    expect(nextPace(200, 651)).toBe(0)
    expect(nextPace(0, 650)).toBe(650)
    expect(nextPace(0, 300)).toBe(300)
    expect(nextPace(300, 100)).toBe(200)
    expect(nextPace(0, 0)).toBe(1)
    expect(nextPace(200, 0)).toBe(100.5)

    expect(stepMs(0)).toBe(520)
    expect(stepMs(400)).toBe(340)
    expect(stepMs(1000)).toBe(520)
    expect(stepMs(100)).toBe(110)
  })

  it('shortens a step by 30 % while two or more wait, never under 110 ms', () => {
    expect(stepMs(400, 1)).toBe(340)
    expect(stepMs(400, 2)).toBeCloseTo(238)
    expect(stepMs(400, 3)).toBeCloseTo(238)
    expect(stepMs(130, 3)).toBe(110)
  })

  it('fades colours over 80 % of a step, 350 ms at most, and drops the cascade when fast', () => {
    expect(fadeMs(520)).toBe(350)
    expect(fadeMs(200)).toBe(160)
    expect(isFast(259)).toBe(true)
    expect(isFast(260)).toBe(false)
  })

  it('keeps three steps ahead at most, and forgets them on a change of direction', () => {
    expect(enqueue(0, 1)).toBe(1)
    expect(enqueue(2, 1)).toBe(3)
    expect(enqueue(3, 1)).toBe(3)
    expect(enqueue(-3, -1)).toBe(-3)
    expect(enqueue(2, -1)).toBe(-1)
    expect(enqueue(-2, 1)).toBe(1)
  })
})

/**
 * A deck whose moves take the time they are given, and that a hurry
 * shortens: what the browser's animations do, on fake timers.
 */
function harness({ at = 0, count = 105, hurries = true } = {}) {
  const moves: { to: number; ms: number }[] = []
  const bounces: Dir[] = []
  const hurried: number[] = []
  const settled: number[] = []
  let end = 0
  let finish = () => {}
  let timer: ReturnType<typeof setTimeout> | undefined
  const run = (ms: number) =>
    new Promise<void>((resolve) => {
      finish = resolve
      end = Date.now() + ms
      timer = setTimeout(resolve, ms)
    })
  const pilot = new DeckPilot(at, count, {
    now: () => Date.now(),
    go: (_from, to, ms) => {
      moves.push({ to, ms })
      return run(ms)
    },
    bounce: (dir) => {
      bounces.push(dir)
      return run(300)
    },
    hurry: (ms) => {
      hurried.push(ms)
      if (!hurries || end - Date.now() <= ms) return
      clearTimeout(timer)
      end = Date.now() + ms
      timer = setTimeout(finish, ms)
    },
    settle: (k) => settled.push(k),
  })
  return { pilot, moves, bounces, hurried, settled }
}

const after = (ms: number) => vi.advanceTimersByTimeAsync(ms)

describe('DeckPilot', () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: 10_000 })
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('plays a lone request in 520 ms, then tells where the deck stopped', async () => {
    const { pilot, moves, settled } = harness()
    pilot.request(1)
    expect(pilot.at).toBe(1)
    expect(moves).toEqual([{ to: 1, ms: 520 }])
    await after(519)
    expect(settled).toEqual([])
    await after(1)
    expect(settled).toEqual([1])
  })

  it('keeps up with a click every 120 ms and stops within 350 ms of the last', async () => {
    const { pilot, moves, settled } = harness()
    for (let n = 0; n < 16; n++) {
      pilot.request(1)
      await after(120)
    }
    expect(pilot.at).toBe(16)
    expect(moves.slice(1).every((m) => m.ms === 110)).toBe(true)
    const last = Date.now() - 120
    await vi.runAllTimersAsync()
    expect(settled.at(-1)).toBe(16)
    expect(Date.now() - last).toBeLessThan(350)
  })

  it('hurries the step under way when a request comes in', async () => {
    const { pilot, hurried, moves } = harness()
    pilot.request(1)
    expect(hurried).toEqual([])
    await after(200)
    pilot.request(1)
    expect(hurried).toEqual([170])
    await after(170)
    expect(moves).toEqual([
      { to: 1, ms: 520 },
      { to: 2, ms: 170 },
    ])
  })

  it('queues three steps at most', async () => {
    const { pilot, moves } = harness({ hurries: false })
    pilot.request(1)
    for (let n = 0; n < 6; n++) {
      await after(10)
      pilot.request(1)
    }
    await vi.runAllTimersAsync()
    expect(moves.map((m) => m.to)).toEqual([1, 2, 3, 4])
    expect(pilot.at).toBe(4)
  })

  it('shortens the steps by 30 % while two or more wait', async () => {
    const { pilot, moves } = harness({ hurries: false })
    for (let n = 0; n < 4; n++) {
      pilot.request(1)
      await after(150)
    }
    await vi.runAllTimersAsync()
    expect(moves.map((m) => m.ms)).toEqual([520, 110, 127.5, 127.5])
    expect(pilot.at).toBe(4)
  })

  it('catches up the same way going up', async () => {
    const { pilot, moves } = harness({ at: 104, hurries: false })
    for (let n = 0; n < 4; n++) {
      pilot.request(-1)
      await after(150)
    }
    await vi.runAllTimersAsync()
    expect(moves).toEqual([
      { to: 103, ms: 520 },
      { to: 102, ms: 110 },
      { to: 101, ms: 127.5 },
      { to: 100, ms: 127.5 },
    ])
  })

  it('forgets the waiting steps when the direction changes', async () => {
    const { pilot, moves } = harness({ hurries: false })
    pilot.request(1)
    await after(100)
    pilot.request(1)
    await after(100)
    pilot.request(1)
    await after(100)
    pilot.request(-1)
    await vi.runAllTimersAsync()
    expect(moves.map((m) => m.to)).toEqual([1, 0])
  })

  it('only bounces at either end, once, whatever was queued', async () => {
    const { pilot, moves, bounces, settled } = harness({ at: 0, count: 3 })
    pilot.request(-1)
    await after(50)
    pilot.request(-1)
    pilot.request(-1)
    await vi.runAllTimersAsync()
    expect(bounces).toEqual([-1])
    expect(moves).toEqual([])
    expect(pilot.at).toBe(0)
    expect(settled).toEqual([0])

    pilot.request(1)
    pilot.request(1)
    pilot.request(1)
    await vi.runAllTimersAsync()
    expect(pilot.at).toBe(2)
    expect(bounces).toEqual([-1, 1])
  })

  it('jumps to a band at normal speed, but not in the middle of a step', async () => {
    const { pilot, moves, settled } = harness()
    pilot.request(1)
    pilot.jump(4)
    await vi.runAllTimersAsync()
    expect(moves).toEqual([{ to: 1, ms: 520 }])

    pilot.jump(1) // where it already is, or off the deck: nothing
    pilot.jump(-1)
    pilot.jump(105)
    expect(moves).toHaveLength(1)

    pilot.jump(7)
    expect(moves.at(-1)).toEqual({ to: 7, ms: 520 })
    await vi.runAllTimersAsync()
    expect(settled.at(-1)).toBe(7)

    pilot.jump(0) // the first ad is on the deck too
    expect(moves.at(-1)).toEqual({ to: 0, ms: 520 })
    pilot.dispose() // gone mid-jump: it stops there, once
    await vi.runAllTimersAsync()
    expect(settled.slice(-2)).toEqual([7, 0])
  })

  it('runs what was asked during a jump once it lands', async () => {
    const { pilot, moves } = harness()
    pilot.jump(5)
    await after(100)
    pilot.request(1)
    expect(moves).toHaveLength(1) // it waits for the jump to land
    await vi.runAllTimersAsync()
    expect(moves.map((m) => m.to)).toEqual([5, 6])
  })

  it('repeats a held button sooner and sooner, and stops when it is let go', async () => {
    const { pilot, moves } = harness()
    const asked = vi.spyOn(pilot, 'request')
    pilot.press(1)
    expect(asked).toHaveBeenCalledTimes(1)
    await after(379)
    expect(asked).toHaveBeenCalledTimes(1)
    await after(1)
    expect(asked).toHaveBeenCalledTimes(2)
    await after(304)
    expect(asked).toHaveBeenCalledTimes(3)
    await after(244)
    expect(asked).toHaveBeenCalledTimes(4)
    for (let n = 0; n < 12; n++) await after(80)
    const count = asked.mock.calls.length
    expect(count).toBeGreaterThan(8)
    await after(80)
    expect(asked.mock.calls.length).toBe(count + 1) // floored at 80 ms

    const at = pilot.at
    pilot.release()
    await vi.runAllTimersAsync()
    expect(asked.mock.calls.length).toBe(count + 1)
    expect(pilot.at).toBe(at) // the step under way ends, the waiting ones are dropped
    expect(moves.at(-1)?.to).toBe(at)
  })

  it('plays every click of a button that was not held', async () => {
    const { pilot } = harness({ hurries: false })
    pilot.request(1)
    pilot.press(1)
    pilot.release()
    pilot.press(1)
    pilot.release()
    await vi.runAllTimersAsync()
    expect(pilot.at).toBe(3)
  })

  it('holds one button at a time: a second press replaces the first', async () => {
    const { pilot } = harness()
    const asked = vi.spyOn(pilot, 'request')
    pilot.press(1)
    pilot.press(1)
    pilot.release()
    await after(2000)
    expect(asked).toHaveBeenCalledTimes(2)
  })

  it('stops a held arrow key where the deck is when it is let go', async () => {
    const { pilot } = harness({ hurries: false })
    pilot.key(1, false)
    pilot.key(1, false)
    pilot.keyUp() // separate presses are all played
    await vi.runAllTimersAsync()
    expect(pilot.at).toBe(2)

    pilot.key(1, false)
    pilot.key(1, true)
    pilot.key(1, true)
    pilot.keyUp()
    await vi.runAllTimersAsync()
    expect(pilot.at).toBe(3)

    pilot.key(1, false)
    pilot.key(1, false)
    pilot.keyUp() // pressed again one at a time: all played again
    await vi.runAllTimersAsync()
    expect(pilot.at).toBe(5)
  })

  it('takes one step per 40 px of scrolling, and forgets a pause of 150 ms', async () => {
    const { pilot } = harness()
    const asked = vi.spyOn(pilot, 'request')
    pilot.wheel(39)
    expect(asked).not.toHaveBeenCalled()
    pilot.wheel(1)
    expect(asked).toHaveBeenLastCalledWith(1)
    pilot.wheel(120) // a notch of a wheel: one ad, not three
    expect(asked).toHaveBeenCalledTimes(2)
    pilot.wheel(-30)
    await after(149)
    pilot.wheel(-10)
    expect(asked).toHaveBeenLastCalledWith(-1)
    pilot.wheel(-30)
    await after(150)
    pilot.wheel(-30)
    expect(asked).toHaveBeenCalledTimes(3)

    await after(150)
    pilot.wheel(30)
    await after(100)
    pilot.wheel(5)
    await after(60) // 160 ms after the first, but 60 after the last: the same scroll
    pilot.wheel(5)
    expect(asked).toHaveBeenCalledTimes(4)
  })

  it('follows a smaller deck, and drops what is pending once disposed', async () => {
    const { pilot, moves, settled } = harness({ at: 6, count: 7 })
    pilot.dispose() // nothing under way: nothing to tell
    expect(settled).toEqual([])
    pilot.resize(3)
    expect(pilot.at).toBe(2)
    pilot.request(1)
    await vi.runAllTimersAsync()
    expect(moves).toEqual([])
    expect(settled).toEqual([2])

    await after(1000)
    pilot.press(-1) // held, with a held key and a scroll on top
    await after(380)
    pilot.key(-1, true)
    pilot.wheel(-10)
    pilot.dispose()
    expect(settled).toEqual([2, 1]) // it stops on the card it was bringing in
    await after(100)
    pilot.wheel(-30) // the scroll from before was forgotten…
    expect(moves.map((m) => m.to)).toEqual([1])
    await after(60)
    pilot.wheel(-10) // …not this one, still under way
    await vi.runAllTimersAsync()
    expect(moves.map((m) => m.to)).toEqual([1, 0]) // and no repeat of the held button
    expect(settled).toEqual([2, 1, 0])

    // Mounted again, clicks and key presses are played whole.
    pilot.request(1)
    pilot.press(1)
    pilot.release()
    await vi.runAllTimersAsync()
    expect(pilot.at).toBe(2)
    pilot.key(-1, false)
    pilot.key(-1, false)
    pilot.keyUp()
    await vi.runAllTimersAsync()
    expect(pilot.at).toBe(0)
  })
})
