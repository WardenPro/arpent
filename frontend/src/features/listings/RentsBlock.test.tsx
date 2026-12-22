import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import type { ListingFull, RentMarket } from '../../api/client'
import { makeCard } from '../../test/utils'
import { RentsBlock } from './RentsBlock'

const text = (el: Element) => el.textContent!.replace(/[\u00a0\u202f]/g, ' ')

const market: RentMarket = {
  surface_band: [30, 70],
  summaries: [
    { scope: 'nearby', radius_m: 2000, n: 2 },
    { scope: 'commune', name: 'Nancy', n: 12, median: 800, p25: 700, p75: 910 },
    { scope: 'department', name: '54', n: 80, median: 650, p25: 560, p75: 720 },
  ],
  nearby: [
    { id: 'r/1', price: 780, surface: 48.6, rooms: 2, city: 'Nancy', dist_m: 340.2 },
    { id: 'r3', price: 500, surface: 31, rooms: 1, dist_m: 900 },
    { id: 'r2', price: 690, dist_m: 1540, removed_at: 1_700_000_000 },
  ],
  reference: { commune: 'Nancy', year: 2025, rent: 720, low: 560, high: 940 },
}

function show(rents: RentMarket | null | undefined, price: number | null = 600) {
  const listing = { ...makeCard('a1'), kind: 'for_rent', price } as ListingFull
  render(<RentsBlock listing={listing} rents={rents} />, { wrapper: MemoryRouter })
  return screen.getByRole('region', { name: 'Loyers aux alentours' })
}

/** Each heading, and whether it sits right, above its figures. */
const heads = (table: HTMLElement) =>
  within(table)
    .getAllByRole('columnheader')
    .map((h) => [h.textContent, h.classList.contains('text-right')])

const cells = (table: HTMLElement) =>
  within(table)
    .getAllByRole('row')
    .slice(1)
    .map((r) => within(r).getAllByRole('cell').map(text))

describe('RentsBlock', () => {
  it('sets the rent beside each scale, judged by the closest one with a median', () => {
    const block = show(market)
    expect(text(block)).toContain('Ce bien est 25 % sous le loyer médian (Nancy, 800 € /mois).')
    const table = screen.getByRole('table', { name: 'Loyers de biens comparables, de 30 à 70 m²' })
    expect(cells(table)).toEqual([
      ['À moins de 2 km', 'trop peu d’annonces', '—', '2'],
      ['Nancy', '800 € /mois', '700 € – 910 €', '12'],
      ['Département 54', '650 € /mois', '560 € – 720 €', '80'],
    ])
    expect(heads(table)).toEqual([
      ['Secteur', false],
      ['Loyer médian', true],
      ['La moitié des loyers', true],
      ['Annonces', true],
    ])
    expect(text(block)).toContain('Positions souvent approximatives.')
    expect(text(block)).not.toContain('€/m²')
  })

  it('lists the nearest rentals, each a link to its ad', () => {
    show(market)
    const table = screen.getByRole('table', { name: 'Locations comparables à proximité' })
    expect(cells(table)).toEqual([
      ['2 pièces, Nancy', '340 m', '49 m²', '780 € /mois', 'en ligne'],
      ['1 pièce', '900 m', '31 m²', '500 € /mois', 'en ligne'],
      ['Location', '1,5 km', '—', '690 € /mois', expect.stringMatching(/^retirée le 1[45] nov/)],
    ])
    expect(heads(table)).toEqual([
      ['Bien', false],
      ['Distance', true],
      ['Surface', true],
      ['Loyer', true],
      ['Annonce', false],
    ])
    expect(within(table).getByRole('link', { name: '2 pièces, Nancy' })).toHaveAttribute(
      'href',
      '/annonces/r%2F1',
    )
  })

  it('gives the « Carte des loyers » estimate, with its interval when known', () => {
    expect(text(show(market))).toContain(
      'Loyer estimé pour cette surface à Nancy : 720 € /mois, entre 560 € et 940 €, charges comprises, non meublé (Carte des loyers 2025, ANIL).',
    )
  })

  it.each([{ low: null }, { high: null }])('omits an interval missing a bound', (gone) => {
    const block = show({ ...market, reference: { ...market.reference!, ...gone } })
    expect(text(block)).toContain('720 € /mois, charges comprises')
  })

  it.each([
    [800, 'au niveau du loyer médian'],
    [1000, '25 % au-dessus du loyer médian'],
  ])('compares a rent of %i € to the median', (price, said) => {
    expect(text(show(market, price))).toContain(`Ce bien est ${said} (`)
  })

  it('compares nothing without a rent, or without a median', () => {
    expect(text(show(market, null))).not.toContain('Ce bien est')
  })

  it.each([
    ['no answer', undefined],
    ['no comparable', { summaries: [{ scope: 'department' as const, name: '54', n: 0 }] }],
  ])('says so when there is %s', (_name, rents) => {
    const block = show(rents as RentMarket | undefined)
    expect(text(block)).toBe(
      'Loyers aux alentoursAucune location comparable dans nos annonces, ni autour ni dans le département.',
    )
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('names no surface range when the ad gives no surface', () => {
    show({ ...market, surface_band: null })
    expect(screen.getByRole('table', { name: 'Loyers de biens comparables' })).toBeInTheDocument()
  })

  it.each([{ p25: null }, { p75: null }])('leaves out a range missing a bound', (gone) => {
    show({
      nearby: [],
      summaries: [{ scope: 'commune', name: 'Nancy', n: 5, median: 800, p25: 7, p75: 9, ...gone }],
    })
    expect(cells(screen.getByRole('table'))).toEqual([['Nancy', '800 € /mois', '—', '5']])
  })
})
