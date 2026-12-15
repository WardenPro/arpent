import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ListingDetail } from '../../api/client'
import { makeCard } from '../../test/utils'
import { PriceHistoryBlock } from './PriceHistoryBlock'

const DAY = 86_400
// 14 Sept. 2026, noon in Paris.
const T0 = Date.UTC(2026, 8, 14, 10) / 1000

type Level = ListingDetail['price_history'][number]

function level(day: number, price: number, lastDay: number | null): Level {
  return {
    observed_at: T0 + day * DAY,
    price,
    last_observed_at: lastDay === null ? null : T0 + lastDay * DAY,
  }
}

function show(levels: Level[] | undefined, kind = 'for_sale') {
  const detail = { listing: makeCard('a1', { kind }), price_history: levels } as ListingDetail
  return render(<PriceHistoryBlock detail={detail} />)
}

// Intl writes thousands with a narrow no-break space: plain spaces here.
const flat = (text: string | null) => (text ?? '').replace(/\s/g, ' ')
const texts = (els: Iterable<Element>) => [...els].map((e) => flat(e.textContent))

describe('PriceHistoryBlock', () => {
  it('sums up the drops, draws the steps and lists every level', () => {
    // The last sighting falls a few hours after day 100: days are rounded.
    const { container } = show([
      level(0, 400_000, 49),
      level(50, 380_000, 74),
      level(75, 360_000, 100),
    ])
    const section = container.querySelector('section')!
    expect(section.className).toBe('flex flex-col gap-3')
    const title = screen.getByRole('heading', { level: 2, name: 'Historique du prix' })
    expect(title.className).toBe('text-lg font-semibold')

    const summary = section.querySelector('p')!
    expect(summary.className).toBe('text-sm text-muted')
    expect(summary.textContent).toBe(
      '2 baisses en 100 jours : −10 % depuis la première observation. Dernier prix observé pendant 25 jours.',
    )
    expect(within(summary).getByText('−10 %').className).toBe('font-medium text-fg')

    const curve = screen.getByRole('img')
    expect(flat(curve.getAttribute('aria-label'))).toBe(
      'Courbe du prix : 400 000 € le 14 sept. 2026, 380 000 € le 3 nov. 2026, 360 000 € le 28 nov. 2026',
    )
    expect(curve.className).toBe('relative m-2 h-24')
    expect(curve.parentElement!.className).toBe('max-w-xl text-xs text-muted')
    const svg = curve.querySelector('svg')!
    expect(svg.getAttribute('class')).toBe('absolute inset-0 size-full overflow-visible')
    expect(svg.getAttribute('viewBox')).toBe('0 0 100 100')
    expect(svg.getAttribute('preserveAspectRatio')).toBe('none')
    expect(svg.getAttribute('aria-hidden')).toBe('true')
    const line = svg.querySelector('polyline')!
    expect(line.getAttribute('points')).toBe('0,0 50,0 50,50 75,50 75,100 100,100')
    expect(line.getAttribute('fill')).toBe('none')
    expect(line.getAttribute('vector-effect')).toBe('non-scaling-stroke')
    expect(line.getAttribute('class')).toBe('stroke-accent')
    const dots = [...curve.querySelectorAll('span')]
    expect(dots.map((d) => [d.style.left, d.style.top])).toEqual([
      ['0%', '0%'],
      ['50%', '50%'],
      ['75%', '100%'],
    ])
    expect(dots[0]!.className).toBe(
      'absolute -mt-1.5 -ml-1.5 size-3 rounded-full border-2 border-bg bg-accent',
    )
    const axis = curve.nextElementSibling!
    expect(axis.className).toBe('flex justify-between')
    expect(texts(axis.children)).toEqual(['14 sept. 2026', '23 déc. 2026'])

    const list = screen.getByRole('list')
    expect(list.className).toBe('flex flex-col gap-1 text-sm')
    const items = within(list).getAllByRole('listitem')
    expect(items.map((li) => texts(li.children))).toEqual([
      ['14 sept. 2026', '400 000 €'],
      ['3 nov. 2026', '380 000 €', '−5 %'],
      ['28 nov. 2026', '360 000 €', '−5,3 %'],
    ])
    expect(items[1]!.className).toBe('flex flex-wrap gap-x-4 tabular-nums')
    expect([...items[1]!.children].map((c) => c.className)).toEqual([
      'w-28 text-muted',
      'font-medium',
      'text-success-fg',
    ])
  })

  it('rounds the spans to whole days', () => {
    show([level(0, 400_000, 0.9), level(1.4, 380_000, 2.6)])
    expect(screen.getByText(/1 baisse en/).textContent).toBe(
      '1 baisse en 3 jours : −5 % depuis la première observation. Dernier prix observé pendant 1 jour.',
    )
  })

  it('counts a raise apart from a drop, and says a price back where it started', () => {
    show([level(0, 100_000, 9), level(10, 90_000, 19), level(20, 100_000, 30)])
    expect(screen.getByText(/1 baisse et 1 hausse/).textContent).toBe(
      '1 baisse et 1 hausse en 30 jours : 0 % depuis la première observation. Dernier prix observé pendant 10 jours.',
    )
    const raise = screen.getByText('+11,1 %')
    expect(raise.className).toBe('text-accent-fg')
    expect(screen.getByText('−10 %').className).toBe('text-success-fg')
  })

  it('says raises alone, and reads a rent by the month', () => {
    show([level(0, 800, 4), level(5, 820, 6), level(7, 850, 10)], 'for_rent')
    expect(screen.getByText(/2 hausses en/).textContent).toBe(
      '2 hausses en 10 jours : +6,3 % depuis la première observation. Dernier prix observé pendant 3 jours.',
    )
    expect(texts(screen.getAllByRole('listitem')[2]!.children)).toContain('850 € /mois')
  })

  it('draws levels seen in the same second without dividing by zero', () => {
    const { container } = show([level(0, 200_000, null), level(0, 100_000, null)])
    expect(container.querySelector('polyline')!.getAttribute('points')).toBe(
      '0,0 0,0 0,100 100,100',
    )
    expect(screen.getByText(/1 baisse en/).textContent).toContain(
      '1 baisse en 0 jour : −50 % depuis la première observation. Dernier prix observé pendant 0 jour.',
    )
  })

  it('says in one line a price that never moved', () => {
    const { container } = show([level(0, 250_000, 12)])
    const line = container.querySelector('p')!
    expect(line.className).toBe('text-sm text-muted')
    expect(flat(line.textContent)).toBe(
      'Prix inchangé depuis la première observation, le 14 sept. 2026 : 250 000 € sur 12 jours.',
    )
    expect(line.querySelector('span')!.className).toBe('font-medium text-fg')
    expect(flat(line.querySelector('span')!.textContent)).toBe('250 000 €')
    expect(screen.queryByRole('img')).toBeNull()
    expect(screen.queryByRole('list')).toBeNull()
  })

  it('takes a level at the price of the one before for the same price, seen again', () => {
    show([level(0, 100_000, 4), level(5, 100_000, 10)])
    expect(flat(screen.getByText(/Prix inchangé/).textContent)).toBe(
      'Prix inchangé depuis la première observation, le 14 sept. 2026 : 100 000 € sur 10 jours.',
    )
    expect(screen.queryByRole('img')).toBeNull()
  })

  it('counts no day for a price seen once', () => {
    show([level(3, 250_000, null)])
    expect(flat(screen.getByText(/Prix inchangé/).textContent)).toBe(
      'Prix inchangé depuis la première observation, le 17 sept. 2026 : 250 000 € sur 0 jour.',
    )
  })

  it('shows nothing for an ad never priced', () => {
    expect(show([]).container.innerHTML).toBe('')
    expect(show(undefined).container.innerHTML).toBe('')
  })
})
