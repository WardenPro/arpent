import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { ConsultedAgents, type ConsultedAgent } from './ConsultedAgents'

const BUDGET: ConsultedAgent = {
  agent: 'conseiller-budget',
  name: 'Le Conseiller budget',
  initials: 'CB',
  color: '#b4581c',
  question: 'Quelle mensualité pour 200 000 € ?',
  ok: true,
  tools: ['borrowing_capacity', 'rent_estimate'],
}
const ZONE: ConsultedAgent = {
  agent: 'analyste-zone',
  name: 'L’Analyste de zone',
  initials: 'AZ',
  color: '#0f5c66',
  question: 'Nancy ou Metz ?',
  ok: true,
  tools: [],
}
const row = (name: string) => {
  const item = screen.getByText(name).closest('li')
  if (!item) throw new Error(`no row for ${name}`)
  return within(item)
}

describe('ConsultedAgents', () => {
  it('names each specialist, the tools it ran and the question it was put', async () => {
    render(<ConsultedAgents tools={[{ ok: true, consulted: [BUDGET, ZONE] }]} />)
    const block = screen.getByRole('region', { name: 'Spécialistes consultés' })
    expect(within(block).getByText('2 spécialistes consultés')).toBeInTheDocument()
    const budget = row('Le Conseiller budget')
    expect(budget.getByText('Capacité d’emprunt · Loyer estimé')).toBeInTheDocument()
    const question = budget.getByText('Question posée : « Quelle mensualité pour 200 000 € ? »')
    expect(question).not.toBeVisible()
    await userEvent.click(screen.getByText('Le Conseiller budget'))
    expect(question).toBeVisible()
    expect(
      budget.getByText('Outils utilisés : Capacité d’emprunt · Loyer estimé'),
    ).toBeInTheDocument()
    // One that answered without a tool is told as such.
    const zone = row('L’Analyste de zone')
    expect(zone.getByText('sans outil')).toBeInTheDocument()
    expect(zone.queryByText(/Outils utilisés/)).toBeNull()
  })

  it('counts an agent asked in both rounds once, with a row for each question', () => {
    const again = { ...BUDGET, question: 'Et sur 25 ans ?' }
    render(
      <ConsultedAgents
        tools={[
          { ok: true, consulted: [BUDGET] },
          { ok: true, consulted: [again] },
        ]}
      />,
    )
    expect(screen.getByText('1 spécialiste consulté')).toBeInTheDocument()
    expect(screen.getAllByText('Le Conseiller budget')).toHaveLength(2)
  })

  it('says who is thinking while they do, and who never answered', () => {
    const { name, question, agent, initials, color } = ZONE
    const asked = { name, question, agent, initials, color }
    const tools = [{ ok: true, consulted: [{ ...BUDGET, ok: false }] }, { consulted: [asked] }]
    const { rerender } = render(<ConsultedAgents tools={tools} pending />)
    expect(screen.getByText('Consultation de 2 spécialistes…')).toBeInTheDocument()
    expect(row('L’Analyste de zone').getByText('réfléchit…')).toBeInTheDocument()
    expect(row('L’Analyste de zone').queryByText(/Outils utilisés/)).toBeNull()
    expect(row('Le Conseiller budget').getByText('n’a pas répondu')).toBeInTheDocument()
    // The stream broke: nobody is thinking any more.
    rerender(<ConsultedAgents tools={tools} />)
    expect(screen.getByText('2 spécialistes consultés')).toBeInTheDocument()
    expect(row('L’Analyste de zone').getByText('n’a pas répondu')).toBeInTheDocument()
  })

  it('shows nothing when nobody was consulted', () => {
    const { container } = render(<ConsultedAgents tools={[{ ok: true }, { consulted: [] }]} />)
    expect(container).toBeEmptyDOMElement()
  })
})
