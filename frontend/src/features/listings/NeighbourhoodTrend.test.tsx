import { cleanup, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ListingDetail, PriceTrend } from '../../api/client'
import { makeCard } from '../../test/utils'
import { MarketBlock } from './MarketBlock'
import { NeighbourhoodTrend } from './NeighbourhoodTrend'

const TREND: PriceTrend = {
  basis: 'built',
  unit: '€/m²',
  scope: null,
  property_type: 'apartment',
  radius_m: 1000,
  min_sales: 8,
  surface_band: [46.8, 109.2],
  years: [
    { year: 2020, n: 8, median: 5000 },
    { year: 2021, n: 20, median: 4900 },
    { year: 2022, n: 3, median: null },
    { year: 2023, n: 1250, median: 5300 },
    { year: 2024, n: 20, median: 5400 },
  ],
  from_year: 2020,
  to_year: 2024,
  change_pct: 8,
  listing_value: 3600,
}

/** Narrow and non-breaking spaces as plain ones. */
const plain = (text: string | null) => (text ?? '').replace(/[\u202f\u00a0]/g, ' ')

/** A copy of the markup with those spaces made plain, texts and labels alike. */
function spaced(node: HTMLElement): HTMLElement {
  const copy = node.cloneNode(true) as HTMLElement
  const texts = document.createTreeWalker(copy, NodeFilter.SHOW_TEXT)
  while (texts.nextNode()) texts.currentNode.textContent = plain(texts.currentNode.textContent)
  for (const el of copy.querySelectorAll('[aria-label]')) {
    el.setAttribute('aria-label', plain(el.getAttribute('aria-label')))
  }
  return copy
}

function show(over: Partial<PriceTrend> = {}) {
  render(<NeighbourhoodTrend trend={{ ...TREND, ...over }} />)
  return screen.getByRole('figure', { name: 'Tendance du quartier' })
}

const chart = (fig: HTMLElement) => within(fig).getByRole('img')
const paths = (fig: HTMLElement) =>
  [...fig.querySelectorAll('path')].map((p) => p.getAttribute('d'))
const paragraphs = (fig: HTMLElement) =>
  [...fig.querySelectorAll('p')].map((p) => plain(p.textContent))

describe('NeighbourhoodTrend', () => {
  it('draws the curve, the ad across it, and the same figures as a table', () => {
    const fig = show()
    expect(spaced(fig)).toMatchInlineSnapshot(`
      <figure
        aria-labelledby="_r_0_"
        class="flex flex-col gap-2"
      >
        <figcaption>
          <h3
            class="text-sm font-medium"
            id="_r_0_"
          >
            Tendance du quartier
          </h3>
          <p
            class="text-sm text-muted"
          >
            Médiane annuelle des ventes (DVF), en 
            €/m²
             : 
            appartements de 47 à 109 m²
            , à moins de
             
            1
             km de l’annonce.
          </p>
        </figcaption>
        <p
          class="text-sm text-muted"
        >
          <span
            class="font-medium text-fg"
          >
            +8 % en 4 ans
          </span>
           
          · de 
          5 000
           à 
          5 400 €/m²
           entre 
          2020
           et
           
          2024
        </p>
        <div
          class="grid items-start gap-4 @3xl:grid-cols-[minmax(0,1fr)_auto]"
        >
          <div
            aria-label="Médiane des ventes par année, de 5 000 €/m² en 2020 à 5 400 €/m² en 2024. Ce bien : 3 600 €/m²."
            class="pt-5 pr-4 pb-6 pl-12 text-xs"
            role="img"
          >
            <div
              class="relative h-40"
            >
              <span
                class="absolute inset-x-0 border-t border-line"
                style="top: 100%;"
              >
                <span
                  class="absolute right-full -translate-y-1/2 pr-2 text-muted tabular-nums"
                >
                  3 500
                </span>
              </span>
              <span
                class="absolute inset-x-0 border-t border-line"
                style="top: 75%;"
              >
                <span
                  class="absolute right-full -translate-y-1/2 pr-2 text-muted tabular-nums"
                >
                  4 000
                </span>
              </span>
              <span
                class="absolute inset-x-0 border-t border-line"
                style="top: 50%;"
              >
                <span
                  class="absolute right-full -translate-y-1/2 pr-2 text-muted tabular-nums"
                >
                  4 500
                </span>
              </span>
              <span
                class="absolute inset-x-0 border-t border-line"
                style="top: 25%;"
              >
                <span
                  class="absolute right-full -translate-y-1/2 pr-2 text-muted tabular-nums"
                >
                  5 000
                </span>
              </span>
              <span
                class="absolute inset-x-0 border-t border-line"
                style="top: 0%;"
              >
                <span
                  class="absolute right-full -translate-y-1/2 pr-2 text-muted tabular-nums"
                >
                  5 500
                </span>
              </span>
              <svg
                aria-hidden="true"
                class="absolute inset-0 size-full overflow-visible"
                preserveAspectRatio="none"
                viewBox="0 0 100 100"
              >
                <path
                  class="stroke-(--series-2)"
                  d="M0,25L25,30"
                  fill="none"
                  stroke-linejoin="round"
                  stroke-width="2"
                  vector-effect="non-scaling-stroke"
                />
                <path
                  class="stroke-(--series-2)"
                  d="M75,10L100,5"
                  fill="none"
                  stroke-linejoin="round"
                  stroke-width="2"
                  vector-effect="non-scaling-stroke"
                />
              </svg>
              <span
                class="absolute inset-x-0 border-t border-dashed border-accent"
                style="top: 95%;"
              >
                <span
                  class="absolute bottom-0 left-0 font-medium whitespace-nowrap text-accent-fg"
                >
                  Ce bien 
                  3 600 €/m²
                </span>
              </span>
              <span
                class="absolute inset-y-0"
                style="left: 0%;"
              >
                <span
                  class="absolute -ml-1 -mt-1 size-2 rounded-full bg-(--series-2)"
                  style="top: 25%;"
                />
                <span
                  class="absolute top-full -translate-x-1/2 pt-1.5 text-muted"
                >
                  2020
                </span>
              </span>
              <span
                class="absolute inset-y-0"
                style="left: 25%;"
              >
                <span
                  class="absolute -ml-1 -mt-1 size-2 rounded-full bg-(--series-2)"
                  style="top: 30%;"
                />
                <span
                  class="absolute top-full -translate-x-1/2 pt-1.5 text-muted"
                >
                  2021
                </span>
              </span>
              <span
                class="absolute inset-y-0"
                style="left: 50%;"
              >
                <span
                  class="absolute top-full -translate-x-1/2 pt-1.5 text-muted"
                >
                  2022
                </span>
              </span>
              <span
                class="absolute inset-y-0"
                style="left: 75%;"
              >
                <span
                  class="absolute -ml-1 -mt-1 size-2 rounded-full bg-(--series-2)"
                  style="top: 10%;"
                />
                <span
                  class="absolute top-full -translate-x-1/2 pt-1.5 text-muted"
                >
                  2023
                </span>
              </span>
              <span
                class="absolute inset-y-0"
                style="left: 100%;"
              >
                <span
                  class="absolute -ml-1 -mt-1 size-2 rounded-full bg-(--series-2)"
                  style="top: 5%;"
                />
                <span
                  class="absolute top-full -translate-x-1/2 pt-1.5 text-muted"
                >
                  2024
                </span>
              </span>
            </div>
          </div>
          <table
            class="text-sm whitespace-nowrap [&_td]:px-3 [&_td]:py-1 [&_th]:px-3 [&_th]:py-1 [&_tr]:border-t [&_tr]:border-line"
          >
            <caption
              class="sr-only"
            >
              Prix médian et ventes par année
            </caption>
            <thead
              class="text-xs text-muted"
            >
              <tr>
                <th
                  class="text-left font-normal"
                  scope="col"
                >
                  Année
                </th>
                <th
                  class="text-right font-normal"
                  scope="col"
                >
                  Médiane
                </th>
                <th
                  class="text-right font-normal"
                  scope="col"
                >
                  Ventes
                </th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th
                  class="text-left font-normal"
                  scope="row"
                >
                  2020
                </th>
                <td
                  class="text-right font-medium tabular-nums"
                >
                  5 000 €/m²
                </td>
                <td
                  class="text-right text-muted tabular-nums"
                >
                  8
                </td>
              </tr>
              <tr>
                <th
                  class="text-left font-normal"
                  scope="row"
                >
                  2021
                </th>
                <td
                  class="text-right font-medium tabular-nums"
                >
                  4 900 €/m²
                </td>
                <td
                  class="text-right text-muted tabular-nums"
                >
                  20
                </td>
              </tr>
              <tr>
                <th
                  class="text-left font-normal"
                  scope="row"
                >
                  2022
                </th>
                <td
                  class="text-right font-medium tabular-nums"
                >
                  —
                </td>
                <td
                  class="text-right text-muted tabular-nums"
                >
                  3
                </td>
              </tr>
              <tr>
                <th
                  class="text-left font-normal"
                  scope="row"
                >
                  2023
                </th>
                <td
                  class="text-right font-medium tabular-nums"
                >
                  5 300 €/m²
                </td>
                <td
                  class="text-right text-muted tabular-nums"
                >
                  1 250
                </td>
              </tr>
              <tr>
                <th
                  class="text-left font-normal"
                  scope="row"
                >
                  2024
                </th>
                <td
                  class="text-right font-medium tabular-nums"
                >
                  5 400 €/m²
                </td>
                <td
                  class="text-right text-muted tabular-nums"
                >
                  20
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p
          class="text-xs text-muted"
        >
          Source : DVF, ventes notariées. Pas de médiane pour une année de moins de 
          8
           
          ventes.
        </p>
      </figure>
    `)
  })

  it('says who is counted and how far, the change, and the floor of a year', () => {
    expect(paragraphs(show())).toEqual([
      'Médiane annuelle des ventes (DVF), en €/m² : appartements de 47 à 109 m², à moins de 1 km de l’annonce.',
      '+8 % en 4 ans · de 5 000 à 5 400 €/m² entre 2020 et 2024',
      'Source : DVF, ventes notariées. Pas de médiane pour une année de moins de 8 ventes.',
    ])
  })

  it('breaks the curve at a year without a median and keeps its count', () => {
    const fig = show()
    expect(paths(fig)).toEqual(['M0,25L25,30', 'M75,10L100,5'])
    const rows = within(within(fig).getByRole('table', { name: 'Prix médian et ventes par année' }))
      .getAllByRole('row')
      .map((r) => [...r.children].map((c) => plain(c.textContent)))
    expect(rows).toEqual([
      ['Année', 'Médiane', 'Ventes'],
      ['2020', '5 000 €/m²', '8'],
      ['2021', '4 900 €/m²', '20'],
      ['2022', '—', '3'],
      ['2023', '5 300 €/m²', '1 250'],
      ['2024', '5 400 €/m²', '20'],
    ])
    expect(plain(chart(fig).getAttribute('aria-label'))).toBe(
      'Médiane des ventes par année, de 5 000 €/m² en 2020 à 5 400 €/m² en 2024. Ce bien : 3 600 €/m².',
    )
  })

  it('leaves the ad out when it has no value on this basis', () => {
    const fig = show({ listing_value: null })
    expect(within(fig).queryByText(/Ce bien/)).not.toBeInTheDocument()
    expect(plain(chart(fig).getAttribute('aria-label'))).toBe(
      'Médiane des ventes par année, de 5 000 €/m² en 2020 à 5 400 €/m² en 2024.',
    )
    // The scale then holds the medians alone: 4 900 to 5 400.
    expect(paths(fig)).toEqual(['M0,66.67L25,83.33', 'M75,16.67L100,0'])
  })

  it('scales to an ad above every median', () => {
    expect(paths(show({ listing_value: 5900 }))).toEqual(['M0,80L25,88', 'M75,56L100,48'])
  })

  it.each([
    [2.4, 'Stable sur 4 ans'],
    [-2.4, 'Stable sur 4 ans'],
    [2.5, '+3 % en 4 ans'],
    [-2.6, '−3 % en 4 ans'],
    [-12.2, '−12 % en 4 ans'],
  ])('reads a change of %s %% as « %s »', (change_pct, text) => {
    expect(paragraphs(show({ change_pct }))[1]).toMatch(
      new RegExp(`^${text.replace('+', '\\+')} · de `),
    )
  })

  it('counts the period between the two years measured', () => {
    expect(paragraphs(show({ from_year: 2021, to_year: 2024 }))[1]).toBe(
      '+8 % en 3 ans · de 5 000 à 5 400 €/m² entre 2021 et 2024',
    )
  })

  it.each<[Partial<PriceTrend>, string]>([
    [{ property_type: 'house', surface_band: null }, 'en €/m² : maisons, à moins de 1 km'],
    [
      { property_type: 'immeuble', radius_m: 2000 },
      ': logements de tout type de 47 à 109 m², à moins de 2 km',
    ],
    [
      { property_type: null, radius_m: 3000 },
      ': logements de tout type de 47 à 109 m², à moins de 3 km',
    ],
    [
      {
        property_type: 'land',
        scope: 'terrain à bâtir',
        unit: '€/m² de terrain',
        surface_band: [420, 980],
      },
      'en €/m² de terrain : terrains à bâtir de 420 à 980 m², à moins de 1 km',
    ],
    [
      { property_type: 'land', scope: 'terrain nu, tous usages', surface_band: null },
      ': terrains nus, tous usages, à moins de 1 km',
    ],
    [
      { property_type: 'parking', unit: '€', surface_band: null },
      'en € : dépendances (garages, parkings), à moins de 1 km',
    ],
  ])('names the sales of %j', (over, text) => {
    expect(paragraphs(show(over))[0]).toContain(text)
  })

  it('prices a parking whole', () => {
    const fig = show({ unit: '€', listing_value: 5100 })
    expect(plain(within(fig).getByText(/Ce bien/).textContent)).toBe('Ce bien 5 100 €')
    expect(within(fig).getAllByRole('cell')[0]).toHaveTextContent(/^5.000 €$/)
  })

  it('labels every other year once they are too many for the axis', () => {
    const years = Array.from({ length: 8 }, (_, i) => ({ year: 2017 + i, n: 9, median: 3000 + i }))
    const fig = show({ years, from_year: 2017, to_year: 2024 })
    const labels = [...chart(fig).querySelectorAll('span.top-full')].map((s) => s.textContent)
    expect(labels).toEqual(['2018', '2020', '2022', '2024'])
    expect(paths(fig)).toHaveLength(1)
    cleanup()
    const seven = show({ years: years.slice(1), from_year: 2018 })
    expect(seven.querySelectorAll('span.top-full')).toHaveLength(7)
    cleanup()
    // Every third of fifteen, counted back from the last year.
    const fifteen = Array.from({ length: 15 }, (_, i) => ({ year: 2010 + i, n: 9, median: 3000 }))
    const long = show({ years: fifteen, from_year: 2010 })
    expect([...long.querySelectorAll('span.top-full')].map((s) => s.textContent)).toEqual([
      '2012',
      '2015',
      '2018',
      '2021',
      '2024',
    ])
  })
})

describe('MarketBlock', () => {
  const detail = (over: Partial<ListingDetail>): ListingDetail => ({
    listing: { ...makeCard('a1'), description: null },
    price_history: [],
    sales: [],
    cells: [],
    ...over,
  })

  it('opens on the trend, and shows it even alone', () => {
    const { container, rerender } = render(<MarketBlock detail={detail({ trend: TREND })} />)
    expect(screen.getByRole('heading', { level: 2, name: 'Marché' }).nextElementSibling).toBe(
      screen.getByRole('figure', { name: 'Tendance du quartier' }),
    )
    rerender(<MarketBlock detail={detail({ trend: null })} />)
    expect(container).toBeEmptyDOMElement()
    rerender(
      <MarketBlock
        detail={detail({ cells: [{ res: 8, cell: 'c8', n: 12, median_ppsqm: 4300 }] })}
      />,
    )
    expect(screen.getByRole('heading', { level: 2, name: 'Marché' })).toBeInTheDocument()
    expect(screen.queryByRole('figure')).not.toBeInTheDocument()
  })
})
