import { act, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Commune, CommunesMap, MapReference } from '../../api/client'
import { SPLIT } from '../../test/mapFixtures'
import { PanelProviders } from '../../test/PanelProviders'
import { stubApi } from '../../test/utils'
import { fromCommunes } from '../listings/map/choropleth'
import { PriceRamp } from '../listings/map/PriceRamp'
import { ZoneCard } from '../listings/map/ZoneCard'
import { CommunePanel } from './CommunePanel'
import { Legend } from './Legend'
import { rentText, sourceLine } from './rents'

/** The map of rents, coloured with the national estimates (Carte des loyers). */

const REFERENCE: MapReference = {
  source: 'Carte des loyers',
  year: 2025,
  surface: 52,
  furnished: false,
  premium_pct: null,
}
const NANCY: Commune = {
  code_commune: '54395',
  commune: 'Nancy',
  sales: 0,
  rents: 20,
  ads: 21,
  median_ppsqm: 15,
  reference_ppsqm: 12.4,
  by_furnishing: SPLIT,
  lat: 48.69,
  lng: 6.18,
}
const MAP: CommunesMap = {
  type: 'FeatureCollection',
  features: [],
  communes: [NANCY],
  departments: [],
  breaks: [9, 10, 11, 12, 13],
  too_wide: false,
  truncated: false,
  value_kind: 'reference_rent',
  caveats: ['loyers mêlés'],
  reference: REFERENCE,
  zone: {
    communes: 3,
    departments: 0,
    sales: 0,
    rents: 20,
    ads: 21,
    median_ppsqm: 15,
    reference_ppsqm: 11.8,
    by_furnishing: SPLIT,
  },
}
const NO_ADS = { rents: 0, ads: 0, median_ppsqm: null, by_furnishing: null }
const text = (el: Element) => el.textContent!.replace(/[\u00a0\u202f]/g, ' ')

let narrow = false
beforeEach(() => {
  narrow = false
  vi.stubGlobal('matchMedia', () => ({ matches: narrow }))
  stubApi()
})

it.each<[Partial<MapReference>, string]>([
  [{}, 'Carte des loyers 2025 (ANIL), appartement de 52 m², charges comprises, non meublé'],
  [
    { year: null, surface: 52.4 },
    'Carte des loyers (ANIL), appartement de 52 m², charges comprises, non meublé',
  ],
  [
    { furnished: true, premium_pct: 10.25 },
    'Carte des loyers 2025 (ANIL), appartement de 52 m², charges comprises, meublé (non meublé +10,3 %)',
  ],
  [
    { furnished: true },
    'Carte des loyers 2025 (ANIL), appartement de 52 m², charges comprises, meublé',
  ],
])('says what the estimates stand for %j', (extra, line) => {
  expect(sourceLine({ ...REFERENCE, ...extra }).replace(/[\u00a0\u202f]/g, ' ')).toBe(line)
})

it('gives the estimate of a place first, then our ads', () => {
  expect(rentText('Nancy', NANCY)).toBe(
    'Nancy : loyer estimé 12,4 €/m²/mois ; nos annonces 15 €/m²/mois · 20 loyers',
  )
  expect(rentText('Nancy', { reference_ppsqm: 12.4 })).toBe('Nancy : loyer estimé 12,4 €/m²/mois')
  expect(rentText('Nancy', { median_ppsqm: 15 })).toBe(
    'Nancy : pas de loyer estimé ; nos annonces 15 €/m²/mois · 0 loyer',
  )
})

const ramp = (data: CommunesMap) => (
  <PriceRamp kind="for_rent" data={fromCommunes(data)} loading={false} error={false} />
)
const legend = (data: CommunesMap) => <Legend kind="for_rent" data={data} loading={false} />

describe.each([
  ['Carte', legend, 'zone affichée', ' · 21 annonces en ligne'],
  ['the explorer', ramp, 'par commune', ''],
])('the legend of %s', (_, show, where, online) => {
  const region = () => screen.getByRole('region')

  it('shows the estimate, its source, then our ads apart', () => {
    render(show(MAP))
    const said = text(region())
    expect(screen.getByRole('heading')).toHaveTextContent(`Loyers estimés (€/m²/mois) · ${where}`)
    expect(said).toContain('11,8 €/m²/mois · 3 communes')
    expect(said).toContain(`non meublé.Nos annonces : 15 €/m²/mois · 20 loyers${online}Meublé`)
    expect(said.match(/21 annonces/g) ?? []).toHaveLength(online ? 1 : 0)
    expect(screen.getByText('Meublé').nextElementSibling).toHaveTextContent('12 annonces')
    // How to read them is there, folded.
    expect(screen.getByText('Comment lire ces loyers').parentElement).not.toHaveAttribute('open')
    expect(said).toContain('Comment lire ces loyersloyers mêlés.')
    expect(screen.getAllByRole('listitem')).toHaveLength(6)
  })

  it('names the side asked for', () => {
    render(
      show({
        ...MAP,
        furnished: true,
        reference: { ...REFERENCE, furnished: true, premium_pct: 10 },
      }),
    )
    expect(screen.getByRole('heading').textContent).toMatch(/^Loyers estimés.*meublé/)
    expect(text(region())).toContain('meublé (non meublé +10 %)')
  })

  it('stays useful without a single ad', () => {
    const zone = { ...MAP.zone!, ...NO_ADS, by_furnishing: SPLIT }
    render(show({ ...MAP, zone }))
    expect(text(region())).toContain('11,8 €/m²/mois')
    expect(text(region())).toContain(
      `Nos annonces : pas assez de loyers dans la zone${online && ' · 0 annonce en ligne'}`,
    )
    expect(screen.queryByText('Meublé')).toBeNull()
    expect(text(region())).not.toContain('Aucun loyer')
  })

  it('is that of our ads when no estimate colours the map', () => {
    render(show({ ...MAP, reference: null }))
    expect(screen.getByRole('heading')).toHaveTextContent('Loyers demandés')
    expect(text(region())).toContain('15 €/m²/mois · 20 loyers · 3 communes')
    expect(text(region())).not.toMatch(/estimé|Carte des loyers|Nos annonces/)
  })

  it('has one colour for a single estimate, none without', () => {
    const one = { ...MAP, breaks: [], zone: { ...MAP.zone!, median_ppsqm: null } }
    const { rerender } = render(show(one))
    expect(screen.getAllByRole('listitem')).toHaveLength(1)
    rerender(show({ ...one, zone: { ...one.zone, median_ppsqm: 15, reference_ppsqm: null } }))
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })

  it('says so where nothing at all is known', () => {
    render(show({ ...MAP, zone: null }))
    expect(text(region())).toContain('Aucun loyer exploitable dans la zone.')
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })

  it('folds the source and our ads under one line on a phone', () => {
    narrow = true
    const { rerender } = render(show(MAP))
    const fold = () => screen.getAllByRole('group')[0]!
    expect(fold()).not.toHaveAttribute('open')
    expect(text(fold().querySelector('summary')!)).toBe('Nos annonces : 15 €/m²/mois')
    expect(fold()).toHaveTextContent('Carte des loyers 2025')
    expect(fold()).toHaveTextContent('12 annonces')
    rerender(show({ ...MAP, caveats: [], zone: { ...MAP.zone!, ...NO_ADS } }))
    expect(fold().querySelector('summary')).toHaveTextContent('Source des loyers estimés')
    expect(fold()).not.toHaveTextContent('Comment lire')
  })
})

it('sets six classes in two columns on a phone, the unit left to the title', () => {
  narrow = true
  const { rerender } = render(legend(MAP))
  const items = () => screen.getAllByRole('listitem').map(text)
  expect(items()).toEqual(['< 9', '9 – 10', '10 – 11', '11 – 12', '12 – 13', '≥ 13'])
  expect(screen.getByRole('list')).toHaveClass('grid-flow-col', 'grid-rows-3')
  // Three classes or fewer fill their own rows.
  rerender(legend({ ...MAP, breaks: [9, 10] }))
  expect(screen.getByRole('list')).not.toHaveClass('grid-flow-col')
  rerender(legend({ ...MAP, breaks: [9, 10, 11] }))
  expect(screen.getByRole('list')).toHaveClass('grid-flow-col')
  rerender(legend({ ...MAP, reference: null }))
  expect(items()[1]).toBe('9 – 10 €/m²/mois')
  expect(screen.getByRole('list')).not.toHaveClass('grid-flow-col')
  narrow = false
  act(() => void window.dispatchEvent(new Event('resize')))
  rerender(legend(MAP))
  expect(items()[1]).toBe('9 – 10 €/m²/mois')
  expect(screen.getByRole('list')).not.toHaveClass('grid-flow-col')
})

it('leaves the sales as they were', () => {
  render(<Legend kind="for_sale" data={MAP} loading={false} />)
  expect(text(screen.getByRole('region'))).toContain('Prix de vente (€/m², ventes)')
  expect(text(screen.getByRole('region'))).toContain('15 €/m² · 0 vente · 3 communes')
  render(<PriceRamp kind="for_sale" data={fromCommunes(MAP)} loading={false} error={false} />)
  expect(text(screen.getByRole('region', { name: 'Légende des prix' }))).toContain(
    '15 €/m² · 0 vente · 3 communes',
  )
})

describe.each<[string, (c: Commune, reference?: MapReference | null) => void]>([
  [
    'the panel of a commune',
    (commune, reference = REFERENCE) =>
      void render(
        <CommunePanel
          commune={commune}
          kind="for_rent"
          filters={{}}
          reference={reference}
          onClose={() => {}}
        />,
        { wrapper: PanelProviders },
      ),
  ],
  [
    'the card of the explorer',
    (commune, reference = REFERENCE) => {
      const c = fromCommunes({ ...MAP, communes: [commune], reference })
      render(
        <ZoneCard
          zone={{
            source: 'commune',
            code: '54395',
            label: 'Nancy',
            value: commune.reference_ppsqm ?? commune.median_ppsqm ?? null,
            rents: c.rents?.get('54395'),
            estimated: c.reference !== undefined,
          }}
          rental
          codes={[]}
          max={4}
          onCompare={() => {}}
          onClose={() => {}}
        />,
      )
    },
  ],
])('%s', (_, show) => {
  const said = () => text(document.body)
  const FALLBACK = 'Pas de loyer estimé ici : la couleur est celle de nos annonces.'

  it('has the estimate first, then the median of our ads', () => {
    show(NANCY)
    expect(said()).toMatch(/Loyer estimé ?12,4 €\/m²\/mois.*Nos annonces( : )?15 €\/m²\/mois/)
    expect(screen.getByText('Meublé')).toBeVisible()
    expect(said()).not.toContain(FALLBACK)
  })

  it('has the estimate alone where we have no ad', () => {
    show({ ...NANCY, ...NO_ADS })
    expect(said()).toMatch(/Loyer estimé ?12,4 €\/m²\/mois/)
    expect(said()).not.toMatch(/Nos annonces( : )?(—|\d|Comparer)|Meublé|Pas de|Aucun/)
  })

  it('says when the figure is that of our ads, for want of an estimate', () => {
    show({ ...NANCY, reference_ppsqm: null })
    expect(said()).toMatch(/Nos annonces( : )?15 €\/m²\/mois/)
    expect(said()).toContain(FALLBACK)
    expect(said()).not.toMatch(/Loyer estimé(?!—)/)
  })

  it('invents nothing without either', () => {
    show({ ...NANCY, ...NO_ADS, reference_ppsqm: null })
    expect(said()).toMatch(/Loyer estimé—|Pas de loyer connu/)
    expect(said()).not.toContain(FALLBACK)
  })

  it('is as before on a map of our ads alone', () => {
    show(NANCY, null)
    expect(said()).toMatch(/Loyer médian ?15 €|Médiane 12,4 €/)
    expect(said()).not.toContain('estimé')
  })
})

it('cites the estimates in the panel of a commune, and whose total it gives', () => {
  const panel = (reference: MapReference | null, commune = NANCY) => (
    <CommunePanel
      commune={commune}
      caveats={['un seul côté']}
      kind="for_rent"
      filters={{}}
      reference={reference}
      onClose={() => {}}
    />
  )
  const { rerender } = render(panel(REFERENCE), { wrapper: PanelProviders })
  const said = () => text(screen.getByRole('complementary'))
  expect(said()).toContain('Carte des loyers 2025 (ANIL)')
  expect(said()).toContain('Nos annonces : total de la commune dans la zone affichée')
  expect(screen.getByRole('group')).toHaveTextContent('Comment lire ces loyersun seul côté.')
  rerender(panel(REFERENCE, { ...NANCY, reference_ppsqm: null }))
  expect(said()).not.toContain('Carte des loyers')
  rerender(panel(null))
  expect(said()).not.toContain('Carte des loyers')
  expect(said()).toContain('Total de la commune dans la zone affichée')
  expect(screen.queryByRole('group')).toBeNull()
  expect(said()).toContain('un seul côté.')
})
