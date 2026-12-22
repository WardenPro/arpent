import { act, fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ListingsBlock } from '../../api/chats'
import { makeCard, renderPage, stubApi } from '../../test/utils'
import { DeckPilot } from './deckPilot'
import { ListingsBlockView } from './ListingsBlockView'

const BLOCK: ListingsBlock = {
  type: 'listings',
  title: 'Immeubles sous le plafond',
  listing_ids: ['b1', 'b2', 'b3'],
  filters: {},
  total: 3,
}

const ads = (n: number) =>
  Array.from({ length: n }, (_, k) =>
    makeCard(`b${k + 1}`, { city: `Ville b${k + 1}`, price: 100_000 + k * 1000 }),
  )

function deck(cards = ads(3)) {
  stubApi({ 'GET /api/v1/listings/cards': () => ({ body: cards }) })
  const onOpenRight = vi.fn()
  const { unmount } = renderPage(<ListingsBlockView block={BLOCK} onOpenRight={onOpenRight} />)
  const region = screen.getByRole('region', { name: BLOCK.title })
  const button = (name: string) => within(region).getByRole('button', { name })
  return {
    region,
    onOpenRight,
    unmount,
    group: () => within(region).getByRole('group', { name: /la meilleure en premier/ }),
    next: () => button('Annonce suivante'),
    back: () => button('Annonce précédente'),
  }
}

/** The card one can read: the others are stacked behind it, hidden from assistive tech. */
async function topCard(region: HTMLElement) {
  const [card, ...others] = await within(region).findAllByRole('article')
  expect(others).toEqual([])
  if (!card) throw new Error('no card on top')
  return card
}

/** The deck's cards, from the first ad to the last, as placed around the active one. */
function stack(region: HTMLElement) {
  return [...region.querySelectorAll<HTMLElement>('[data-offset]')]
}

function cardAt(region: HTMLElement, offset: number) {
  const card = stack(region).find((c) => c.dataset.offset === String(offset))
  if (!card) throw new Error(`no card at ${offset}`)
  return card
}

describe('ListingsBlockView', () => {
  it('stacks the ads around a fixed frame, the best one in it, and ↓ brings the next one', async () => {
    const { region, next, back } = deck()
    expect(within(await topCard(region)).getByText(/Ville b1/)).toBeInTheDocument()
    expect(
      within(region).getByText('La plus proche de votre demande en premier'),
    ).toBeInTheDocument()
    expect(within(region).getByText('Le meilleur choix')).toBeInTheDocument()
    expect(within(region).getByText('Annonce 1 / 3')).toBeInTheDocument()
    expect(within(region).getByText('Annonce 1 sur 3')).toBeInTheDocument()

    await userEvent.click(next())
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
    expect(within(region).queryByText('Le meilleur choix')).toBeNull()
    // Its line stays, blank, so that the frame does not move up.
    const subtitle = within(region).getByText('La plus proche de votre demande en premier')
    expect(subtitle.nextElementSibling?.textContent).toBe(' ')
    expect(within(region).getByText('Annonce 2 / 3')).toBeInTheDocument()
    expect(await within(region).findByText('Annonce 2 sur 3')).toBeInTheDocument()

    await userEvent.click(next())
    await userEvent.click(next()) // the last one: a bounce, and nothing else
    expect(within(await topCard(region)).getByText(/Ville b3/)).toBeInTheDocument()
    expect(next()).toBeEnabled()
    await userEvent.click(back())
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
  })

  it('shows two bands on each side, then bare slices, each card narrower the farther it is', async () => {
    const { region, next } = deck(ads(7))
    await topCard(region)
    expect(stack(region).map((c) => c.dataset.offset)).toEqual(['0', '1', '2', '3', '4', '5', '6'])
    expect(stack(region).map((c) => c.style.translate)).toEqual([
      '0px',
      '0px 26px',
      '0px 52px',
      '0px 62px',
      '0px 70px',
      '0px 76px',
      '0px 81px',
    ])
    // The bands below read « price · town », the ones above « price · kind ».
    expect(within(cardAt(region, 1)).getByTestId('strip-bottom')).toHaveTextContent(
      '101 000 €Ville b2 (13600)',
    )
    expect(within(cardAt(region, 1)).getByTestId('strip-top')).toHaveTextContent(
      '101 000 €Appartement, 3 pièces, 63 m²',
    )
    expect(stack(region).map((c) => c.className)).toEqual([
      'deck-card on',
      'deck-card',
      'deck-card',
      'deck-card far',
      'deck-card far',
      'deck-card far',
      'deck-card far',
    ])
    expect(stack(region).map((c) => c.style.scale)).toEqual([
      '1',
      '0.96 1',
      '0.96 1',
      '0.949 1',
      '0.938 1',
      '0.927 1',
      '0.916 1',
    ])
    // Only the active ad can be reached; the others are a click on their band.
    expect(stack(region).map((c) => c.querySelector('.deck-face')?.hasAttribute('inert'))).toEqual([
      false,
      true,
      true,
      true,
      true,
      true,
      true,
    ])
    expect(stack(region).map((c) => c.style.getPropertyValue('--d'))).toEqual([
      '0',
      '1',
      '2',
      '3',
      '4',
      '5',
      '6',
    ])

    await userEvent.click(next())
    await userEvent.click(next())
    expect(stack(region).map((c) => c.dataset.offset)).toEqual([
      '-2',
      '-1',
      '0',
      '1',
      '2',
      '3',
      '4',
    ])
    expect(stack(region).map((c) => c.style.translate)).toEqual([
      '0px -52px',
      '0px -26px',
      '0px',
      '0px 26px',
      '0px 52px',
      '0px 62px',
      '0px 70px',
    ])
  })

  it('keeps the frame where it is, as deep as the longest side, and the active card on top', async () => {
    const { region, next } = deck(ads(7))
    await topCard(region)
    const group = within(region).getByRole('group', { name: /la meilleure en premier/ })
    const frame = within(region).getByTestId('deck-frame')
    expect(group.style.paddingTop).toBe('81px')
    expect(group.style.paddingBottom).toBe('81px')
    expect(frame.style.top).toBe('81px')
    expect(frame.style.bottom).toBe('81px')
    const z = () => stack(region).map((c) => Number(c.style.zIndex))
    expect(z()).toEqual([2000, 999, 998, 997, 996, 995, 994])

    await userEvent.click(next())
    await userEvent.click(next())
    await within(region).findByText('Annonce 3 sur 7')
    expect(z()).toEqual([998, 999, 2000, 999, 998, 997, 996])
    expect(frame.style.top).toBe('81px')
  })

  it('counts the ads on each side once five or more are there', async () => {
    const { region, next } = deck(ads(7))
    await topCard(region)
    const counter = (text: string) => within(region).getByText(text)
    expect(counter('6 annonces en dessous')).toHaveStyle({ opacity: '1' })
    // Centred on the slices below the two bands: 14.5 px from the edge.
    expect(counter('6 annonces en dessous').style.translate).toBe('-50% -4.5px')
    expect(counter('0 annonce au-dessus')).toHaveStyle({ opacity: '0' })

    for (let n = 0; n < 2; n++) await userEvent.click(next())
    expect(counter('4 annonces en dessous')).toHaveStyle({ opacity: '0' })
    expect(counter('2 annonces au-dessus')).toHaveStyle({ opacity: '0' })

    for (let n = 0; n < 4; n++) await userEvent.click(next())
    expect(counter('6 annonces au-dessus')).toHaveStyle({ opacity: '1' })
    expect(counter('6 annonces au-dessus').style.translate).toBe('-50% 4.5px')
    expect(counter('0 annonce en dessous')).toHaveStyle({ opacity: '0' })
  })

  it('goes straight to an ad by clicking its band or its slice', async () => {
    const { region } = deck(ads(7))
    await topCard(region)
    await userEvent.click(within(cardAt(region, 4)).getByTestId('strip-bottom'))
    expect(within(await topCard(region)).getByText(/Ville b5/)).toBeInTheDocument()
    await within(region).findByText('Annonce 5 sur 7')
    await userEvent.click(within(cardAt(region, -1)).getByTestId('strip-top'))
    expect(within(await topCard(region)).getByText(/Ville b4/)).toBeInTheDocument()
  })

  it('answers ↑ ↓ on the deck and on its buttons, and a notch of the wheel', async () => {
    const { region, next, back } = deck()
    await topCard(region)
    const group = within(region).getByRole('group', { name: /la meilleure en premier/ })
    group.focus()
    await userEvent.keyboard('{ArrowDown}')
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
    await userEvent.keyboard('{ArrowUp}')
    expect(within(await topCard(region)).getByText(/Ville b1/)).toBeInTheDocument()

    next().focus()
    await userEvent.keyboard('{ArrowDown}')
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
    await userEvent.keyboard('{Enter}')
    expect(within(await topCard(region)).getByText(/Ville b3/)).toBeInTheDocument()
    back().focus()
    await userEvent.keyboard(' ')
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()

    // The page does not scroll under the deck; zooming it still works.
    expect(fireEvent.wheel(group, { deltaY: -120 })).toBe(false)
    expect(within(await topCard(region)).getByText(/Ville b1/)).toBeInTheDocument()
    expect(fireEvent.wheel(group, { deltaY: 120, ctrlKey: true })).toBe(true)
    expect(within(await topCard(region)).getByText(/Ville b1/)).toBeInTheDocument()
    fireEvent.wheel(group, { deltaY: 3 }) // three pixels: not yet
    expect(within(await topCard(region)).getByText(/Ville b1/)).toBeInTheDocument()
    expect(fireEvent.wheel(group, { deltaY: 3, deltaMode: 1 })).toBe(false) // three lines
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
    fireEvent.wheel(group, { deltaY: 0.1, deltaMode: 2 }) // a tenth of a page
    expect(within(await topCard(region)).getByText(/Ville b3/)).toBeInTheDocument()
  })

  it('steps as soon as a button goes down, repeats while it is held, and stops when let go', async () => {
    const { region, next } = deck(ads(7))
    await topCard(region)
    const counter = () => within(region).getByText(/^Annonce \d \/ 7$/).textContent
    const button = next()
    const capture = vi.fn()
    button.setPointerCapture = capture
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
    const fire = (event: () => boolean) => act(async () => void event())
    try {
      await fire(() => fireEvent.pointerDown(button, { button: 0, pointerId: 5 }))
      expect(counter()).toBe('Annonce 2 / 7')
      expect(capture).toHaveBeenCalledWith(5) // held, even off the button
      await wait(380)
      expect(counter()).toBe('Annonce 3 / 7')
      await fire(() => fireEvent.pointerUp(button))
      await fire(() => fireEvent.click(button)) // that press was played already
      await wait(1000)
      expect(counter()).toBe('Annonce 3 / 7')

      await fire(() => fireEvent.click(button)) // a click with no press: Enter, a screen reader
      expect(counter()).toBe('Annonce 4 / 7')
      await fire(() => fireEvent.pointerDown(button, { button: 2 })) // a right click: no step…
      expect(fireEvent.contextMenu(button)).toBe(false) // …and no menu
      await wait(1000)
      expect(counter()).toBe('Annonce 4 / 7')

      // A press the browser takes back (a scroll that starts) stops there too.
      await fire(() => fireEvent.pointerDown(button, { button: 0, pointerId: 6 }))
      await fire(() => fireEvent.pointerCancel(button))
      await wait(1000)
      expect(counter()).toBe('Annonce 5 / 7')
      await fire(() => fireEvent.click(button))
      expect(counter()).toBe('Annonce 6 / 7')
    } finally {
      vi.useRealTimers()
    }
  })

  it('lays every ad out at once with « Tout afficher », and stacks them back', async () => {
    const { region, next } = deck()
    await topCard(region)
    await userEvent.click(next())

    const spread = within(region).getByRole('button', { name: 'Tout afficher' })
    expect(spread).toHaveAttribute('aria-expanded', 'false')
    const group = within(region).getByRole('group', { name: /la meilleure en premier/ })
    await userEvent.click(spread)
    fireEvent.wheel(group, { deltaY: 120 }) // the deck that was there listens no more
    const list = within(region).getByRole('list', { name: /la meilleure en premier/ })
    const items = within(list).getAllByRole('listitem')
    expect(items.map((li) => within(li).getByRole('article').textContent)).toEqual([
      expect.stringMatching(/Ville b1/),
      expect.stringMatching(/Ville b2/),
      expect.stringMatching(/Ville b3/),
    ])
    expect(within(region).queryByRole('button', { name: 'Annonce suivante' })).toBeNull()
    expect(within(region).queryByText('Annonce 2 sur 3')).toBeNull()

    const stackBack = within(region).getByRole('button', { name: 'Empiler' })
    expect(stackBack).toHaveAttribute('aria-expanded', 'true')
    expect(stackBack).toHaveAttribute('aria-controls', list.id)
    await userEvent.click(stackBack)
    expect(within(region).queryByRole('list')).toBeNull()
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
  })

  it('lets go of the deck when the block goes away', async () => {
    const dispose = vi.spyOn(DeckPilot.prototype, 'dispose')
    try {
      const { region, unmount } = deck()
      await topCard(region)
      dispose.mockClear()
      unmount()
      expect(dispose).toHaveBeenCalledOnce()
    } finally {
      dispose.mockRestore()
    }
  })

  it('a single ad is a card without arrows, and the ways out stay', async () => {
    const { region, onOpenRight } = deck([makeCard('b1')])
    await topCard(region)
    expect(within(region).queryByRole('button', { name: 'Annonce suivante' })).toBeNull()
    expect(within(region).queryByRole('button', { name: 'Tout afficher' })).toBeNull()
    expect(stack(region)).toEqual([])
    expect(within(region).getByRole('link', { name: 'Voir tous les résultats' })).toHaveAttribute(
      'href',
      '/annonces',
    )
    await userEvent.click(within(region).getByRole('button', { name: /Ouvrir à droite/ }))
    expect(onOpenRight).toHaveBeenCalledWith(BLOCK)
  })
})

interface Played {
  el: Element
  keyframes: Keyframe[]
  options: KeyframeAnimationOptions
}

/**
 * Web Animations, which jsdom lacks, held until the test lets them end: what
 * the deck does mid-step can be seen. Cards are 300 px tall.
 */
function holdAnimations() {
  const played: Played[] = []
  const pending: (() => void)[] = []
  function animate(this: Element, keyframes: Keyframe[], options: KeyframeAnimationOptions) {
    played.push({ el: this, keyframes, options })
    const finished = new Promise<void>((resolve) => pending.push(resolve))
    return { finished } as unknown as Animation
  }
  Object.defineProperty(Element.prototype, 'animate', {
    value: animate,
    configurable: true,
    writable: true,
  })
  const height = vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(300)
  // The clock stands still unless a test moves it: requests in a row are close ones.
  vi.useFakeTimers({ toFake: ['performance'] })
  return {
    played,
    /** What played on `el` itself, and inside it. */
    on: (el: Element) => played.filter((p) => p.el === el),
    inside: (el: Element) => played.filter((p) => p.el !== el && el.contains(p.el)),
    finish: () => act(async () => pending.splice(0).forEach((end) => end())),
    /** Time passes: the next request comes alone. */
    later: () => vi.advanceTimersByTime(1000),
    restore: () => {
      Reflect.deleteProperty(Element.prototype, 'animate')
      height.mockRestore()
      vi.useRealTimers()
    },
  }
}

describe('ListingsBlockView, mid-step', () => {
  let anim: ReturnType<typeof holdAnimations>
  beforeEach(() => {
    anim = holdAnimations()
  })
  afterEach(() => anim.restore())

  const z = (region: HTMLElement) => stack(region).map((c) => Number(c.style.zIndex))

  it('unfolds the next ad from its band, above all the others until it is in place', async () => {
    const { region, next } = deck(ads(7))
    await topCard(region)
    await userEvent.click(next())
    const card = cardAt(region, 0)
    const [open] = anim.on(card)
    expect(open?.keyframes.map((k) => k.clipPath)).toEqual([
      'inset(274px 0px 0px 0px round 12px)',
      'inset(0px 0px 0px 0px round 12px)',
    ])
    // From the band's width to the frame's, on the deck's curve.
    expect(open?.keyframes.map((k) => k.scale)).toEqual(['0.96 1', '1 1'])
    expect(open?.keyframes[0]?.easing).toBe('cubic-bezier(.32, .72, 0, 1)')
    expect(open?.options.duration).toBe(520)
    const group = within(region).getByRole('group', { name: /la meilleure en premier/ })
    expect(group.style.getPropertyValue('--deck-step')).toBe('520ms')
    expect(group.style.getPropertyValue('--deck-fade')).toBe('350ms')

    // Mid-step the stacking order is still the old one: nothing flashes in front.
    expect(z(region)).toEqual([1000, 2000, 998, 997, 996, 995, 994])
    expect(within(region).getByText('Annonce 2 / 7')).toBeInTheDocument()
    expect(within(region).getByText('Annonce 1 sur 7')).toBeInTheDocument()
    await anim.finish()
    expect(z(region)).toEqual([999, 2000, 999, 998, 997, 996, 995])
    expect(await within(region).findByText('Annonce 2 sur 7')).toBeInTheDocument()

    anim.later()
    await userEvent.click(next()) // from any ad, the next one comes from its band
    expect(anim.on(cardAt(region, 0))[0]?.keyframes[0]?.clipPath).toBe(
      'inset(274px 0px 0px 0px round 12px)',
    )
  })

  it('then settles the photo and brings the text in, line after line, the way the deck went', async () => {
    const { region, next, back } = deck(ads(7))
    await topCard(region)
    await userEvent.click(next())
    const card = cardAt(region, 0)
    const [photo, ...lines] = anim.inside(card)
    expect(photo?.el).toBe(card.querySelector('[data-part="photo"] > :first-child'))
    expect(photo?.keyframes).toEqual([
      { scale: '1.25', opacity: 0 },
      { scale: '1', opacity: 1 },
    ])
    expect(photo?.options).toMatchObject({ duration: 676, fill: 'backwards' })
    expect(lines.map((l) => l.el)).toEqual([...card.querySelectorAll('[data-part="body"] > *')])
    lines.forEach((line, n) => {
      expect(line.options.delay).toBeCloseTo(520 * (0.14 + n * 0.09))
      expect(line.options).toMatchObject({ duration: 520, fill: 'backwards' })
      expect(line.keyframes).toEqual([
        { opacity: 0, translate: '0 12px' },
        { opacity: 1, translate: '0 0' },
      ])
    })
    await anim.finish()

    anim.later()
    await userEvent.click(back())
    const up = cardAt(region, 0)
    expect(anim.on(up)[0]?.keyframes[0]?.clipPath).toBe('inset(0px 0px 274px 0px round 12px)')
    expect(anim.inside(up).at(-1)?.keyframes[0]).toEqual({ opacity: 0, translate: '0 -12px' })
  })

  it('opens a clicked slice from that slice', async () => {
    const { region } = deck(ads(7))
    await topCard(region)
    await userEvent.click(within(cardAt(region, 4)).getByTestId('strip-bottom'))
    const [open] = anim.on(cardAt(region, 0))
    expect(open?.keyframes[0]).toMatchObject({
      clipPath: 'inset(292px 0px 0px 0px round 12px)',
      scale: '0.938 1',
    })
  })

  it('drops the zoom and the cascade when the requests come fast', async () => {
    const { region, next } = deck(ads(7))
    await topCard(region)
    const group = within(region).getByRole('group', { name: /la meilleure en premier/ })
    await userEvent.click(next())
    await userEvent.click(next())
    await userEvent.click(next())
    await anim.finish()
    const card = cardAt(region, 0)
    expect(within(card).getByRole('article')).toHaveTextContent(/Ville b3/)
    expect(anim.on(card)).toHaveLength(1)
    expect(anim.inside(card)).toEqual([])
    expect(group.style.getPropertyValue('--deck-step')).toBe('110ms')
    expect(group.style.getPropertyValue('--deck-fade')).toBe('88ms')
  })

  it('only nudges the card and its frame past either end', async () => {
    const { region, back } = deck(ads(7))
    await topCard(region)
    await userEvent.click(back())
    const nudge = [{ transform: 'none' }, { transform: 'translateY(-7px)' }, { transform: 'none' }]
    const options = { duration: 300, easing: 'ease-out' }
    expect(anim.on(cardAt(region, 0))).toMatchObject([{ keyframes: nudge, options }])
    expect(anim.on(within(region).getByTestId('deck-frame'))).toMatchObject([
      { keyframes: nudge, options },
    ])
    expect(anim.played).toHaveLength(2)
  })

  it('stops a held arrow key, on the deck or on a button, when it is let go', async () => {
    const { region, group, back } = deck(ads(7))
    await topCard(region)
    const counter = () => within(region).getByText(/^Annonce \d \/ 7$/).textContent
    const key = (target: HTMLElement, key: string, repeat = false) =>
      act(async () => void fireEvent.keyDown(target, { key, repeat }))
    const up = (target: HTMLElement, key: string) =>
      act(async () => void fireEvent.keyUp(target, { key }))

    expect(fireEvent.keyDown(group(), { key: 'ArrowDown' })).toBe(false) // the page stays
    expect(counter()).toBe('Annonce 2 / 7')
    for (let n = 0; n < 3; n++) await key(group(), 'ArrowDown', true)
    await up(group(), 'Shift') // another key: the deck goes on
    await anim.finish()
    expect(counter()).toBe('Annonce 3 / 7')
    await anim.finish()
    expect(counter()).toBe('Annonce 4 / 7')
    await up(group(), 'ArrowDown')
    await anim.finish()
    await anim.finish()
    expect(counter()).toBe('Annonce 4 / 7')

    await key(back(), 'ArrowUp')
    await key(back(), 'ArrowUp', true)
    await key(back(), 'ArrowUp', true)
    expect(counter()).toBe('Annonce 3 / 7')
    await anim.finish()
    expect(counter()).toBe('Annonce 2 / 7')
    await up(back(), 'ArrowUp')
    await anim.finish()
    await anim.finish()
    expect(counter()).toBe('Annonce 2 / 7')
  })

  it('hurries what still moves in the deck when a request comes mid-step', async () => {
    const { region, group, next } = deck(ads(7))
    await topCard(region)
    const moving = (
      playState: AnimationPlayState,
      currentTime: number | null,
      { playbackRate = 1, effect = true } = {},
    ) => ({
      playState,
      currentTime,
      playbackRate,
      effect: effect ? { getComputedTiming: () => ({ endTime: 520 }) } : null,
      updatePlaybackRate: vi.fn(),
    })
    const all = [
      moving('running', 100), // 420 ms left
      moving('running', 0, { playbackRate: 2 }), // twice as fast already: 260 ms left
      moving('running', 410), // ends in time anyway
      moving('finished', 0),
      moving('running', null),
      moving('running', 0, { effect: false }),
    ]
    group().getAnimations = ((options?: GetAnimationsOptions) =>
      options?.subtree ? all : []) as unknown as typeof Element.prototype.getAnimations
    const rates = () => all.map((a) => a.updatePlaybackRate.mock.calls.at(-1)?.[0])

    await userEvent.click(next())
    expect(rates()).toEqual([undefined, undefined, undefined, undefined, undefined, undefined])
    await userEvent.click(next()) // close behind: the new pace is 110 ms
    expect(rates()).toEqual([
      420 / 110,
      (2 * 260) / 110,
      undefined,
      undefined,
      undefined,
      undefined,
    ])
  })

  it('drops the waiting steps when the deck is laid out as a list', async () => {
    const { region, next } = deck(ads(7))
    await topCard(region)
    await userEvent.click(next())
    await userEvent.click(next())
    await userEvent.click(within(region).getByRole('button', { name: 'Tout afficher' }))
    await anim.finish()
    await userEvent.click(within(region).getByRole('button', { name: 'Empiler' }))
    expect(within(region).getByText('Annonce 2 / 7')).toBeInTheDocument()
  })
})
