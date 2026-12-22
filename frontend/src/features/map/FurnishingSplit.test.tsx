import { act, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ByFurnishing, CommunesMap } from '../../api/client'
import { SPLIT } from '../../test/mapFixtures'
import { PriceRamp } from '../listings/map/PriceRamp'
import { fromCommunes } from '../listings/map/choropleth'
import { FurnishingSplit } from './FurnishingSplit'
import { Legend } from './Legend'
import { LegendRents } from './LegendRents'

const NOTE =
  'Les logements comparés ne sont pas les mêmes : à logement égal, un meublé se loue plus cher.'
type Figures = Partial<ByFurnishing['furnished']>
const split = (furnished: Figures, unfurnished: Figures): ByFurnishing => ({
  furnished: { ...SPLIT.unfurnished, n: 9, ...furnished },
  unfurnished: { ...SPLIT.unfurnished, n: 9, ...unfurnished },
})

describe('furnished homes no dearer than the others', () => {
  it.each<[string, Figures, Figures, 'yield' | undefined, boolean]>([
    ['dearer', { rent_ppsqm: 20 }, { rent_ppsqm: 17 }, undefined, false],
    ['cheaper per m²', { rent_ppsqm: 16 }, { rent_ppsqm: 17 }, undefined, true],
    ['the same per m²', { rent_ppsqm: 17 }, { rent_ppsqm: 17 }, undefined, true],
    [
      'cheaper by the month alone',
      { rent_ppsqm: 20, rent_median: 700 },
      { rent_ppsqm: 17, rent_median: 900 },
      undefined,
      true,
    ],
    ['one side unknown', { rent_ppsqm: 16 }, {}, undefined, false],
    ['the other side unknown', {}, { rent_ppsqm: 17 }, undefined, false],
    [
      'a lower yield',
      { rent_ppsqm: 20, yield_pct: 4 },
      { rent_ppsqm: 17, yield_pct: 5 },
      'yield',
      true,
    ],
    [
      'a higher yield, whatever the rents, which are not shown',
      { rent_ppsqm: 16, yield_pct: 5 },
      { rent_ppsqm: 17, yield_pct: 4 },
      'yield',
      false,
    ],
  ])('says why: %s', (_, furnished, unfurnished, figure, said) => {
    render(<FurnishingSplit split={split(furnished, unfurnished)} figure={figure} />)
    expect(screen.queryAllByText(NOTE)).toHaveLength(said ? 1 : 0)
  })
})

const MAP: CommunesMap = {
  type: 'FeatureCollection',
  features: [],
  communes: [],
  departments: [],
  breaks: [10, 15],
  too_wide: false,
  truncated: false,
  value_kind: 'median_asking_rent',
  caveats: ['loyers mêlés'],
  zone: {
    communes: 3,
    departments: 0,
    sales: 0,
    rents: 20,
    ads: 20,
    median_ppsqm: 15,
    by_furnishing: SPLIT,
  },
}

describe('the legend on a phone', () => {
  let narrow = true
  beforeEach(() => {
    narrow = true
    vi.stubGlobal('matchMedia', () => ({ matches: narrow }))
  })
  const fold = () => screen.getByRole('group')

  it.each([
    ['Carte', <Legend key="l" kind="for_rent" data={MAP} loading={false} />],
    [
      'the explorer',
      <PriceRamp key="r" kind="for_rent" data={fromCommunes(MAP)} loading={false} error={false} />,
    ],
  ])('%s: one line for the two sides, the rest folded, all open on a wide screen', (_, legend) => {
    render(legend)
    expect(fold()).not.toHaveAttribute('open')
    expect(fold().querySelector('summary')).toHaveTextContent(/^Meublé 18,2 · Non meublé —$/)
    expect(fold()).toHaveTextContent('12 annonces')
    expect(fold()).toHaveTextContent('loyers mêlés.')

    narrow = false
    act(() => void window.dispatchEvent(new Event('resize')))
    expect(screen.queryByRole('group')).toBeNull()
    expect(screen.getByText('loyers mêlés.')).toBeVisible()
    expect(screen.getByText('Meublé').nextElementSibling).toHaveTextContent('12 annonces')
  })

  it('folds what one side of the rentals leaves out, and nothing when there is nothing', () => {
    const { container, rerender } = render(<LegendRents caveats={['un seul côté']} />)
    expect(fold().querySelector('summary')).toHaveTextContent('Annonces comptées')
    expect(fold()).toHaveTextContent('un seul côté.')
    rerender(<LegendRents caveats={[]} />)
    expect(container).toBeEmptyDOMElement()
    rerender(<LegendRents />)
    expect(container).toBeEmptyDOMElement()
    rerender(<LegendRents split={SPLIT} />)
    expect(fold()).toHaveTextContent('Meublé 18,2')
  })

  it.each([
    ['nothing priced', { ...MAP, zone: null }],
    ['no commune', { ...MAP, zone: { ...MAP.zone!, communes: 0 } }],
  ])('compares no side with %s', (_, data) => {
    render(<Legend kind="for_rent" data={data} loading={false} />)
    expect(screen.queryByText(/^Meublé/)).toBeNull()
    expect(screen.getByText('Aucun loyer exploitable dans la zone.')).toBeVisible()
  })

  it.each([
    ['prices are down', MAP, true],
    ['the box is too wide', { ...MAP, too_wide: true }, false],
    ['nothing is priced', { ...MAP, zone: null }, false],
    [
      'no class can be drawn',
      { ...MAP, breaks: [], zone: { ...MAP.zone!, median_ppsqm: null } },
      false,
    ],
  ])('the explorer compares no side when %s', (_, data, error) => {
    render(<PriceRamp kind="for_rent" data={fromCommunes(data)} loading={false} error={error} />)
    expect(screen.queryByText(/^Meublé/)).toBeNull()
  })

  it.each<[Figures, Figures, string]>([
    [{}, {}, 'Meublé ou non : pas assez d’annonces'],
    [{ rent_ppsqm: 20.284 }, { rent_ppsqm: 17.32 }, 'Meublé 20,28 · Non meublé 17,32'],
    [{}, { rent_ppsqm: 17.32 }, 'Meublé — · Non meublé 17,32'],
  ])('sums up %j and %j', (furnished, unfurnished, line) => {
    render(<LegendRents split={split(furnished, unfurnished)} />)
    expect(fold().querySelector('summary')!.textContent).toBe(line)
  })

  it('stops following the width once gone', () => {
    const removed = vi.spyOn(window, 'removeEventListener')
    const { unmount } = render(<LegendRents split={SPLIT} />)
    unmount()
    expect(removed).toHaveBeenCalledWith('resize', expect.any(Function))
    removed.mockRestore()
  })
})
