import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { ChartBlock } from '../../api/chats'
import { ChartBlockView } from './ChartBlockView'
import { formatValue, niceTicks } from './chartScale'

const DVF: ChartBlock = {
  type: 'chart',
  kind: 'line',
  title: 'Prix médian au m² des appartements, Bordeaux',
  subtitle: 'ventes notariées DVF (prix réels de transaction), T1 2022 à T2 2023',
  unit: '€/m²',
  measure: 'Prix médian au m², par trimestre',
  x: ['T1 2022', 'T2 2022', 'T3 2022', 'T4 2022', 'T1 2023', 'T2 2023'],
  views: [
    {
      label: 'Ville',
      series: [
        { name: 'Bordeaux', values: [4520, 4580, null, 4400, 4200, 4025] },
        { name: 'Département 33', values: [3300, 3310, 3320, 3300, 3250, 3200] },
      ],
    },
    {
      label: 'Communes voisines',
      series: [
        { name: 'Bordeaux', values: [4520, 4580, null, 4400, 4200, 4025] },
        { name: 'Mérignac', values: [3600, 3610, 3620, 3630, 3640, 3650] },
      ],
    },
  ],
  source: 'DVF',
  caveat: 'Trimestre vide : moins de 5 ventes.',
}

describe('ChartBlockView', () => {
  it('titles the chart, gives each line its value and change, and its source', () => {
    render(<ChartBlockView block={DVF} />)
    const fig = screen.getByRole('figure', { name: DVF.title })
    expect(within(fig).getByText(DVF.subtitle!)).toBeInTheDocument()
    const legend = within(fig).getByRole('list', { name: 'Légende' })
    const [city, dep] = within(legend).getAllByRole('listitem')
    expect(city).toHaveTextContent(/Bordeaux4\s025 €\/m²−11 % depuis T1 2022/)
    expect(dep).toHaveTextContent(/Département 333\s200 €\/m²−3 % depuis T1 2022/)
    expect(
      within(fig).getByText('Source : DVF · Trimestre vide : moins de 5 ventes.'),
    ).toBeVisible()
    // The plot is named with its last values, for whoever cannot see it.
    expect(within(fig).getByRole('img')).toHaveAccessibleName(/Bordeaux : 4\s025 €\/m² \(T2 2023\)/)
  })

  it('switches between the town and its sectors', async () => {
    render(<ChartBlockView block={DVF} />)
    const neighbours = screen.getByRole('button', { name: 'Communes voisines' })
    expect(neighbours).toHaveAttribute('aria-pressed', 'false')
    await userEvent.click(neighbours)
    expect(neighbours).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('list', { name: 'Légende' })).toHaveTextContent('Mérignac')
  })

  it('moves the crosshair with the arrows, and keeps the last value across a gap', async () => {
    render(<ChartBlockView block={DVF} />)
    const plot = screen.getByRole('img')
    plot.focus()
    await userEvent.keyboard('{Home}')
    expect(screen.getByText('T1 2022', { selector: '[aria-live]' })).toBeInTheDocument()
    await userEvent.keyboard('{ArrowRight}{ArrowRight}')
    // T3 2022 has too few sales: the legend says the last known one.
    const [city] = within(screen.getByRole('list', { name: 'Légende' })).getAllByRole('listitem')
    expect(city).toHaveTextContent(/4\s580 €\/m²/)
    await userEvent.keyboard('{End}')
    expect(city).toHaveTextContent(/4\s025 €\/m²/)
  })

  it('lists every figure in a table, a gap as a dash', async () => {
    render(<ChartBlockView block={DVF} />)
    await userEvent.click(screen.getByText('Voir les données'))
    const table = screen.getByRole('table', { name: DVF.title })
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(7)
    expect(rows[3]).toHaveTextContent(/T3 2022—3\s320 €\/m²/)
  })

  it('draws the model’s own figures as bars', () => {
    const { container } = render(
      <ChartBlockView
        block={{
          type: 'chart',
          kind: 'bar',
          title: 'Prix au m² des annonces',
          unit: '€/m²',
          x: ['A', 'B'],
          views: [{ label: '', series: [{ name: 'Annonce', values: [1724, 1767] }] }],
          source: 'search_cache',
        }}
      />,
    )
    expect(container.querySelectorAll('rect[rx]')).toHaveLength(3) // two bars + the legend key
    expect(screen.getByRole('list', { name: 'Légende' })).toHaveTextContent('1 767 €/m²')
    expect(screen.queryByRole('group', { name: 'Vue du graphique' })).toBeNull()
  })

  it('draws nothing without points', () => {
    const { container } = render(
      <ChartBlockView block={{ ...DVF, x: [], views: [{ label: 'Ville', series: [] }] }} />,
    )
    expect(container).toBeEmptyDOMElement()
  })
})

describe('chart scale', () => {
  it('picks round steps', () => {
    expect(niceTicks(4025, 4580)).toEqual([4000, 4200, 4400, 4600])
    expect(niceTicks(0, 1767)).toEqual([0, 500, 1000, 1500, 2000])
    expect(niceTicks(5, 5)[0]).toBeLessThan(5)
  })

  it('writes numbers the French way', () => {
    expect(formatValue(4025, '€/m²')).toMatch(/^4\s025 €\/m²$/)
    expect(formatValue(3.25, '%')).toBe('3,3 %')
  })
})
