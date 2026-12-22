import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import type { ListingFull, RentMarket } from '../../api/client'
import { makeCard } from '../../test/utils'
import { RentsBlock } from './RentsBlock'

const text = (el: Element) => el.textContent!.replace(/[\u00a0\u202f]/g, ' ')

/** The furnished rents, then the unfurnished ones: how many, and their median. */
const sides = (furnished: [number, number?], unfurnished: [number, number?]) => ({
  furnished: { n: furnished[0], median: furnished[1] ?? null },
  unfurnished: { n: unfurnished[0], median: unfurnished[1] ?? null },
})
const NONE = sides([0], [0])

const market: RentMarket = {
  surface_band: [30, 70],
  summaries: [
    { scope: 'nearby', radius_m: 2000, n: 2, by_furnishing: NONE },
    {
      scope: 'commune',
      name: 'Nancy',
      n: 12,
      median: 800,
      p25: 700,
      p75: 910,
      by_furnishing: sides([2], [7, 750]),
    },
    {
      scope: 'department',
      name: '54',
      n: 80,
      median: 650,
      p25: 560,
      p75: 720,
      by_furnishing: sides([30, 720], [0]),
    },
  ],
  nearby: [
    {
      id: 'r/1',
      price: 780,
      surface: 48.6,
      rooms: 2,
      city: 'Nancy',
      furnished: true,
      dist_m: 340.2,
    },
    { id: 'r3', price: 500, surface: 31, rooms: 1, furnished: false, dist_m: 900 },
    { id: 'r2', price: 690, dist_m: 1540, removed_at: 1_700_000_000 },
  ],
  reference: { commune: 'Nancy', year: 2025, rent: 720, low: 560, high: 940, furnished: false },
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
      // No ad around says which it is: no line for either side.
      ['Nancy', '800 € /mois', '700 € – 910 €', '12'],
      ['Meublé (2)', 'trop peu d’annonces', '', '2'],
      ['Non meublé (7)', '750 € /mois', '', '7'],
      ['Département 54', '650 € /mois', '560 € – 720 €', '80'],
      ['Meublé (30)', '720 € /mois', '', '30'],
      ['Non meublé (0)', 'trop peu d’annonces', '', '0'],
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
      ['2 pièces, NancyMeublé', '340 m', '49 m²', '780 € /mois', 'en ligne'],
      ['1 pièceNon meublé', '900 m', '31 m²', '500 € /mois', 'en ligne'],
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
    [13.5, 'meublé, dont une prime du meublé de 13,5 % (Carte des loyers 2025, ANIL).'],
    [null, 'meublé (Carte des loyers 2025, ANIL).'],
  ])('says a furnished estimate, with the premium in it: %s', (premium_pct, said) => {
    const reference = { commune: 'Nancy', year: 2025, rent: 820, furnished: true, premium_pct }
    expect(text(show({ ...market, reference }))).toContain(
      `Loyer estimé pour cette surface à Nancy : 820 € /mois, charges comprises, ${said}`,
    )
  })

  it.each([
    // The commune has too few furnished rentals: all of them, and it says so.
    [true, '25 % sous le loyer médian, meublé et non meublé confondus (Nancy, 800 € /mois).'],
    [false, '20 % sous le loyer médian des locations non meublées (Nancy, 750 € /mois).'],
    [null, '25 % sous le loyer médian (Nancy, 800 € /mois).'],
  ])('judges an ad by its own side when it can: furnished %s', (furnished, said) => {
    expect(text(show({ ...market, furnished }))).toContain(`Ce bien est ${said}`)
  })

  it('judges a furnished ad by the furnished rents', () => {
    const summaries = market.summaries!.slice(2)
    expect(text(show({ ...market, summaries, furnished: true }))).toContain(
      'Ce bien est 17 % sous le loyer médian des locations meublées (Département 54, 720 € /mois).',
    )
  })

  it('shows both sides when they count as many ads', () => {
    const [, , department] = market.summaries!
    show({ ...market, summaries: [{ ...department!, by_furnishing: sides([4, 700], [4, 640]) }] })
    expect(cells(screen.getByRole('table', { name: /^Loyers de biens/ })).slice(1)).toEqual([
      ['Meublé (4)', '700 € /mois', '', '4'],
      ['Non meublé (4)', '640 € /mois', '', '4'],
    ])
  })

  it.each([
    [700, 640, 0],
    [640, 640, 1],
    [600, 640, 1],
    [undefined, 640, 0],
    [600, undefined, 0],
  ])('says why furnished rents come out no dearer (%s, %s)', (furnished, unfurnished, notes) => {
    const [, , department] = market.summaries!
    const by_furnishing = sides([4, furnished], [5, unfurnished])
    show({ ...market, summaries: [{ ...department!, by_furnishing }] })
    expect(screen.queryAllByText(/^Les logements comparés ne sont pas les mêmes/)).toHaveLength(
      notes,
    )
  })

  it('gives the premium with one decimal at most', () => {
    const reference = { ...market.reference!, furnished: true, premium_pct: 12.345 }
    expect(text(show({ ...market, reference }))).toContain('prime du meublé de 12,3 % (Carte')
  })

  it('says which ads count in neither side', () => {
    expect(text(show(market))).toContain(
      'moins d’un an. Charges : selon l’annonce. Une annonce qui ne dit pas si elle est meublée ne compte que dans l’ensemble. Positions souvent approximatives.',
    )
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
    [
      'no comparable',
      { summaries: [{ scope: 'department' as const, name: '54', n: 0, by_furnishing: NONE }] },
    ],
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
      summaries: [
        {
          scope: 'commune',
          name: 'Nancy',
          n: 5,
          median: 800,
          p25: 7,
          p75: 9,
          by_furnishing: NONE,
          ...gone,
        },
      ],
    })
    expect(cells(screen.getByRole('table'))).toEqual([['Nancy', '800 € /mois', '—', '5']])
  })
})
