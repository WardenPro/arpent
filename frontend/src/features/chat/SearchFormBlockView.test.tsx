import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import type { SearchFormBlock } from '../../api/chats'
import type { ChatMessage, SearchCriteria } from '../../api/client'
import { renderPage, stubApi } from '../../test/utils'
import { ChatPage } from './ChatPage'
import { Messages } from './Messages'
import { fromDraft, parseNumber, summary, toDraft } from './searchForm'
import { SearchFormBlockView } from './SearchFormBlockView'

const BLOCK: SearchFormBlock = {
  type: 'search_form',
  title: 'Votre appartement',
  subtitle: 'Quelques précisions',
  fields: ['transaction', 'property_type', 'place', 'budget_max', 'rooms_min'],
  values: { property_type: 'apartment' },
}

function draw(
  props: Partial<Parameters<typeof SearchFormBlockView>[0]> = {},
  block: SearchFormBlock = BLOCK,
) {
  const onSubmit = vi.fn()
  render(<SearchFormBlockView block={block} onSubmit={onSubmit} {...props} />)
  return { card: screen.getByRole('region', { name: block.title }), onSubmit }
}

const launch = () => screen.getByRole('button', { name: 'Lancer la recherche' })

describe('summary', () => {
  it('writes the criteria in one line, as a person would read them', () => {
    expect(
      summary({
        transaction: 'buy',
        property_type: 'apartment',
        place: 'Mulhouse',
        radius_km: 10,
        budget_max: 150000,
        rooms_min: 3,
      }),
    ).toBe('Achat · appartement · Mulhouse (10 km) · 150\u202f000\u00a0€ max · 3 pièces min')
  })

  it('says a rent by the month, one room in the singular, and the rest in order', () => {
    expect(
      summary({
        transaction: 'rent',
        property_type: 'house',
        place: 'Annecy',
        radius_km: 0,
        budget_max: 1200,
        surface_min: 80,
        rooms_min: 1,
        goal: 'main_residence',
        notes: 'jardin',
      }),
    ).toBe(
      'Location · maison · Annecy · 1\u202f200\u00a0€/mois max · 80 m² min · 1 pièce min · résidence principale · jardin',
    )
    expect(summary({ goal: 'rental_investment', property_type: 'building' })).toBe(
      'Immeuble · investissement locatif',
    )
    expect(summary({ place: 'Lyon', budget_max: 300000 })).toBe('Lyon · 300\u202f000\u00a0€ max')
    expect(summary({ notes: 'proche gare' })).toBe('Proche gare')
    expect(summary({ transaction: 'buy', property_type: 'land', surface_min: 500 })).toBe(
      'Achat · terrain · 500 m² min',
    )
    expect(summary({ property_type: 'parking' })).toBe('Parking')
    expect(summary({})).toBe('')
  })

  it('writes a kind it does not know as it came', () => {
    // From a server newer than the page: no label yet, the word itself.
    const castle = 'castle' as SearchCriteria['property_type']
    expect(summary({ property_type: castle, place: 'Lyon' })).toBe('Castle · Lyon')
  })
})

describe('the draft', () => {
  it('reads numbers typed the French way', () => {
    expect(parseNumber('150 000')).toBe(150000)
    expect(parseNumber('150\u202f000')).toBe(150000)
    expect(parseNumber('62,5')).toBe(62.5)
    expect(parseNumber('  ')).toBeNull()
    expect(parseNumber('62,55')).toBe(62.55)
    expect(parseNumber('150k')).toBeNaN()
    expect(parseNumber('-3')).toBeNaN()
    // Only digits: not the other ways JavaScript reads a number.
    expect(parseNumber('1e5')).toBeNaN()
    expect(parseNumber('0x1A')).toBeNaN()
  })

  it('keeps what is filled, tidied, and says what is out of bounds', () => {
    const draft = {
      ...toDraft({}),
      transaction: 'buy' as const,
      place: '  Saint-Louis   Neuweg ',
      budget_max: '0',
      surface_min: '100001',
      rooms_min: '2,5',
      radius_km: '101',
      notes: '  ',
    }
    const { criteria, errors } = fromDraft(draft)
    expect(criteria).toEqual({ transaction: 'buy', place: 'Saint-Louis Neuweg' })
    expect(errors).toEqual({
      radius_km: 'Un rayon de 0 à 100 km.',
      budget_max: 'Un montant de 1 à 50 000 000 €.',
      surface_min: 'Une surface de 1 à 100 000 m².',
      rooms_min: 'Un nombre entier de pièces, de 1 à 20.',
    })
    const edges = fromDraft({
      ...toDraft({}),
      budget_max: '1',
      surface_min: '100000',
      rooms_min: '20',
      radius_km: '0',
      goal: 'rental_investment',
      notes: ' calme ',
    })
    expect(edges).toEqual({
      criteria: {
        budget_max: 1,
        surface_min: 100000,
        rooms_min: 20,
        radius_km: 0,
        goal: 'rental_investment',
        notes: 'calme',
      },
      errors: {},
    })
    expect(
      toDraft({ radius_km: 10, budget_max: 150000, surface_min: 62.5, rooms_min: 3 }),
    ).toMatchObject({
      radius_km: '10',
      budget_max: '150\u202f000',
      surface_min: '62,5',
      rooms_min: '3',
      place: '',
    })
    expect(fromDraft(toDraft({ budget_max: 150000, surface_min: 62.5 })).criteria).toEqual({
      budget_max: 150000,
      surface_min: 62.5,
    })
    // A budget may have cents, a radius is whole.
    expect(fromDraft({ ...toDraft({}), budget_max: '850,5', radius_km: '2,5' })).toEqual({
      criteria: { budget_max: 850.5 },
      errors: { radius_km: 'Un rayon de 0 à 100 km.' },
    })
  })

  it('starts empty, and writes a figure with two decimals at most', () => {
    expect(toDraft({})).toEqual({
      transaction: '',
      property_type: '',
      place: '',
      radius_km: '',
      budget_max: '',
      surface_min: '',
      rooms_min: '',
      furnished: '',
      goal: '',
      notes: '',
    })
    expect(toDraft({ budget_max: null, surface_min: 10.1234 })).toMatchObject({
      budget_max: '',
      surface_min: '10,12',
    })
  })
})

describe('SearchFormBlockView', () => {
  it('asks the missing criteria, labelled, with what was said already chosen', () => {
    const { card } = draw()
    expect(within(card).getByRole('heading', { name: 'Votre appartement' })).toBeInTheDocument()
    expect(within(card).getByText('Quelques précisions').tagName).toBe('P')
    expect(within(card).getByRole('status')).toBeEmptyDOMElement()
    const type = within(card).getByRole('group', { name: 'Type de bien' })
    expect(within(type).getByRole('radio', { name: 'Appartement' })).toBeChecked()
    expect(within(type).getAllByRole('radio')).toHaveLength(5)
    const project = within(card).getByRole('group', { name: 'Projet' })
    expect(within(project).getByRole('radio', { name: 'Achat' })).not.toBeChecked()
    expect(within(card).getByLabelText('Commune ou zone')).toHaveValue('')
    expect(within(card).getByLabelText('Rayon')).toHaveValue('0')
    const budget = within(card).getByLabelText('Budget max (€)')
    expect(budget).toHaveAttribute('inputmode', 'numeric')
    expect(budget).toHaveAttribute('placeholder', 'ex. 150 000')
    // Drawn red once wrong.
    expect(budget).toHaveClass('aria-invalid:border-red-500')
    expect(within(card).getByLabelText('Pièces min')).toBeInTheDocument()
    // Only the fields asked for.
    expect(within(card).queryByLabelText('Surface min (m²)')).toBeNull()
    expect(within(card).queryByRole('group', { name: 'Objectif' })).toBeNull()
    expect(within(card).queryByLabelText('Autres critères')).toBeNull()
    expect(launch()).toBeEnabled()
  })

  it('offers rooms when a home is selected and drops that filter for a parking space', async () => {
    const { card, onSubmit } = draw(
      {},
      { ...BLOCK, fields: ['property_type', 'place'], values: {} },
    )
    const form = within(card)
    await userEvent.click(form.getByRole('radio', { name: 'Appartement' }))
    await userEvent.type(form.getByLabelText('Pièces min'), '2')
    await userEvent.click(form.getByRole('radio', { name: 'Maison' }))
    expect(form.getByLabelText('Pièces min')).toHaveValue('2')
    await userEvent.click(form.getByRole('radio', { name: 'Terrain' }))
    expect(form.queryByLabelText('Pièces min')).toBeNull()
    await userEvent.click(form.getByRole('radio', { name: 'Maison' }))
    expect(form.getByLabelText('Pièces min')).toHaveValue('')
    await userEvent.click(form.getByRole('radio', { name: 'Parking' }))
    expect(form.queryByLabelText('Pièces min')).toBeNull()
    await userEvent.click(launch())
    expect(onSubmit).toHaveBeenCalledWith('Parking', { property_type: 'parking' })
  })

  it('asks a rental whether it is furnished, and forgets it on leaving rentals', async () => {
    const { card, onSubmit } = draw()
    const form = within(card)
    const group = () => form.queryByRole('group', { name: 'Meublé ou non' })
    const pick = (name: string) => userEvent.click(form.getByRole('radio', { name }))
    expect(group()).toBeNull()
    await pick('Location')
    expect(
      within(group()!)
        .getAllByRole('radio')
        .map((r) => r.getAttribute('value')),
    ).toEqual(['', 'true', 'false'])
    expect(form.getByRole('radio', { name: 'Tous' })).toBeChecked()
    await pick('Non meublé')
    await pick('Maison')
    expect(form.getByRole('radio', { name: 'Non meublé' })).toBeChecked()
    for (const [away, back] of [
      ['Achat', 'Location'],
      ['Parking', 'Maison'],
      ['Terrain', 'Maison'],
    ] as const) {
      await pick('Meublé')
      await pick(away)
      expect(group()).toBeNull()
      await pick(back)
      expect(form.getByRole('radio', { name: 'Tous' })).toBeChecked()
    }
    // « Tous » is no criterion.
    await userEvent.click(launch())
    expect(onSubmit).toHaveBeenLastCalledWith('Location · maison', {
      transaction: 'rent',
      property_type: 'house',
    })
    await pick('Non meublé')
    await userEvent.click(launch())
    expect(onSubmit).toHaveBeenLastCalledWith('Location · maison · non meublé', {
      transaction: 'rent',
      property_type: 'house',
      furnished: false,
    })
  })

  it('keeps « meublé » said before the project, and sends it with a rental only', async () => {
    const { card, onSubmit } = draw(
      {},
      { ...BLOCK, values: { property_type: 'apartment', furnished: true } },
    )
    await userEvent.click(launch())
    expect(onSubmit).toHaveBeenLastCalledWith('Appartement', { property_type: 'apartment' })
    await userEvent.click(within(card).getByRole('radio', { name: 'Location' }))
    expect(within(card).getByRole('radio', { name: 'Meublé' })).toBeChecked()
    await userEvent.click(launch())
    expect(onSubmit).toHaveBeenLastCalledWith('Location · appartement · meublé', {
      transaction: 'rent',
      property_type: 'apartment',
      furnished: true,
    })
  })

  it('shows what an answered card sent, and leaves one from before the question as it was', () => {
    const sent: SearchCriteria = { transaction: 'rent', place: 'Nancy' }
    const { rerender } = render(
      <SearchFormBlockView block={BLOCK} sent={{ ...sent, furnished: false }} />,
    )
    expect(screen.getByRole('radio', { name: 'Non meublé' })).toBeChecked()
    expect(screen.getByRole('radio', { name: 'Non meublé' })).toBeDisabled()
    rerender(<SearchFormBlockView block={BLOCK} sent={{ ...sent, furnished: null }} />)
    expect(screen.queryByRole('group', { name: 'Meublé ou non' })).toBeNull()
    const asked = { ...BLOCK, fields: [...BLOCK.fields, 'furnished' as const] }
    rerender(<SearchFormBlockView block={asked} sent={sent} />)
    expect(screen.getByRole('radio', { name: 'Tous' })).toBeChecked()
  })

  it('keeps an explicit room filter for a building but hides it on land', async () => {
    const { card } = draw({}, { ...BLOCK, values: { property_type: 'building' } })
    const form = within(card)
    expect(form.getByLabelText('Pièces min')).toBeVisible()
    await userEvent.click(form.getByRole('radio', { name: 'Terrain' }))
    expect(form.queryByLabelText('Pièces min')).toBeNull()
  })

  it('never sends a hidden room count from a prefilled card', async () => {
    const { card, onSubmit } = draw(
      {},
      { ...BLOCK, values: { property_type: 'parking', rooms_min: 3 } },
    )
    expect(within(card).queryByLabelText('Pièces min')).toBeNull()
    await userEvent.click(launch())
    expect(onSubmit).toHaveBeenCalledWith('Parking', { property_type: 'parking' })
  })

  it('groups each choice under its own name', async () => {
    const { card } = draw(
      {},
      { ...BLOCK, fields: ['transaction', 'property_type', 'furnished', 'goal'] },
    )
    await userEvent.click(within(card).getByRole('radio', { name: 'Location' }))
    const names = ['Projet', 'Type de bien', 'Meublé ou non', 'Objectif'].map((group) => {
      const radios = within(within(card).getByRole('group', { name: group })).getAllByRole('radio')
      const [name, ...others] = new Set(radios.map((r) => r.getAttribute('name')))
      expect(others).toEqual([])
      return name
    })
    expect(names.every(Boolean)).toBe(true)
    expect(new Set(names).size).toBe(4)
    const type = within(card).getByRole('group', { name: 'Type de bien' })
    expect(
      within(type)
        .getAllByRole('radio')
        .map((r) => r.getAttribute('value')),
    ).toEqual(['apartment', 'house', 'land', 'building', 'parking'])
    expect(within(type).getByRole('radio', { name: 'Parking' })).toHaveAttribute('value', 'parking')
  })

  it('sends every kind of field as it was changed', async () => {
    const { card, onSubmit } = draw(
      {},
      { ...BLOCK, fields: ['property_type', 'place', 'surface_min', 'goal', 'notes'] },
    )
    await userEvent.click(within(card).getByRole('radio', { name: 'Maison' }))
    await userEvent.type(within(card).getByLabelText('Commune ou zone'), 'Colmar')
    await userEvent.type(within(card).getByLabelText('Surface min (m²)'), '62,5')
    await userEvent.click(within(card).getByRole('radio', { name: 'Investissement locatif' }))
    await userEvent.type(within(card).getByLabelText('Autres critères'), 'balcon')
    await userEvent.click(launch())
    const criteria: SearchCriteria = {
      property_type: 'house',
      place: 'Colmar',
      surface_min: 62.5,
      goal: 'rental_investment',
      notes: 'balcon',
    }
    expect(onSubmit).toHaveBeenCalledExactlyOnceWith(summary(criteria), criteria)
  })

  it('keeps the page where it is when sent', () => {
    const { card } = draw()
    const form = card.querySelector('form')!
    // false: the browser's own submission was prevented.
    expect(fireEvent.submit(form)).toBe(false)
  })

  it('sends nothing while busy, once answered, or with nowhere to send', () => {
    const values = { property_type: 'apartment' as const, place: 'Lyon' }
    for (const props of [{ busy: true }, { sent: null }, { sent: values }]) {
      const onSubmit = vi.fn()
      const { container, unmount } = render(
        <SearchFormBlockView block={{ ...BLOCK, values }} onSubmit={onSubmit} {...props} />,
      )
      fireEvent.submit(container.querySelector('form')!)
      expect(onSubmit).not.toHaveBeenCalled()
      unmount()
    }
    // Without a conversation, nothing is called: no error is reported.
    const reported: unknown[] = []
    const onError = (e: ErrorEvent) => {
      reported.push(e.error)
      e.preventDefault()
    }
    window.addEventListener('error', onError)
    const { container } = render(<SearchFormBlockView block={{ ...BLOCK, values }} />)
    fireEvent.submit(container.querySelector('form')!)
    window.removeEventListener('error', onError)
    expect(reported).toEqual([])
  })

  it('sends its line and its criteria, from the keyboard too', async () => {
    const { card, onSubmit } = draw()
    await userEvent.click(within(card).getByRole('radio', { name: 'Achat' }))
    await userEvent.type(within(card).getByLabelText('Commune ou zone'), 'Mulhouse')
    await userEvent.selectOptions(within(card).getByLabelText('Rayon'), '10')
    await userEvent.type(within(card).getByLabelText('Budget max (€)'), '150 000')
    await userEvent.type(within(card).getByLabelText('Pièces min'), '3{Enter}')
    const criteria: SearchCriteria = {
      transaction: 'buy',
      property_type: 'apartment',
      place: 'Mulhouse',
      radius_km: 10,
      budget_max: 150000,
      rooms_min: 3,
    }
    expect(onSubmit).toHaveBeenCalledExactlyOnceWith(summary(criteria), criteria)
  })

  it('asks for a rent by the month once a rental is chosen', async () => {
    const { card } = draw()
    await userEvent.click(within(card).getByRole('radio', { name: 'Location' }))
    expect(within(card).getByLabelText('Loyer max (€ par mois)')).toHaveAttribute(
      'placeholder',
      'ex. 900',
    )
    expect(within(card).queryByLabelText('Budget max (€)')).toBeNull()
  })

  it('shows every kind of field, and a radius the list does not have', () => {
    draw(
      {},
      {
        ...BLOCK,
        subtitle: '',
        fields: ['place', 'surface_min', 'goal', 'notes'],
        values: { place: 'Annecy', radius_km: 15, notes: 'calme' },
      },
    )
    expect(screen.queryByText('Quelques précisions')).toBeNull()
    // No empty line under the title.
    expect(screen.getByRole('heading').nextElementSibling?.tagName).toBe('FORM')
    expect(screen.getByLabelText('Commune ou zone')).toHaveValue('Annecy')
    const radius = screen.getByLabelText('Rayon')
    expect(radius).toHaveValue('15')
    expect(
      within(radius)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Commune seule', '5 km', '10 km', '15 km', '20 km', '30 km', '50 km', '100 km'])
    expect(screen.getByLabelText('Surface min (m²)')).toHaveAttribute('inputmode', 'decimal')
    const goal = screen.getByRole('group', { name: 'Objectif' })
    expect(within(goal).getByRole('radio', { name: 'Résidence principale' })).not.toBeChecked()
    expect(screen.getByLabelText('Autres critères')).toHaveValue('calme')
    expect(screen.getByLabelText('Autres critères')).toHaveClass('resize-y', 'border-line')
    expect(screen.getByLabelText('Autres critères')).toHaveAttribute('maxlength', '300')
    expect(screen.getByLabelText('Commune ou zone')).toHaveAttribute('maxlength', '80')
  })

  it('a radius brought back to the town alone is not sent', async () => {
    const { onSubmit } = draw(
      {},
      {
        ...BLOCK,
        values: { property_type: 'apartment', place: 'Annecy', radius_km: 10 },
      },
    )
    await userEvent.selectOptions(screen.getByLabelText('Rayon'), '0')
    await userEvent.click(launch())
    expect(onSubmit).toHaveBeenCalledWith('Appartement · Annecy', {
      property_type: 'apartment',
      place: 'Annecy',
    })
  })

  it('says what is wrong where it is, and sends nothing', async () => {
    const { card, onSubmit } = draw()
    const rooms = within(card).getByLabelText('Pièces min')
    await userEvent.type(rooms, '2,5')
    await userEvent.click(launch())
    expect(onSubmit).not.toHaveBeenCalled()
    expect(rooms).toHaveAttribute('aria-invalid', 'true')
    expect(rooms).toHaveAccessibleDescription('Un nombre entier de pièces, de 1 à 20.')
    expect(rooms).toHaveFocus()
    await userEvent.clear(rooms)
    await userEvent.type(rooms, '3')
    await userEvent.click(launch())
    expect(rooms).not.toHaveAttribute('aria-invalid')
    // Nothing left under it.
    expect(rooms.closest('label')).toHaveTextContent(/^Pièces min$/)
    expect(onSubmit).toHaveBeenCalledOnce()
  })

  it('says a wrong budget or surface on its own field', async () => {
    const { card, onSubmit } = draw({}, { ...BLOCK, fields: ['budget_max', 'surface_min'] })
    const budget = within(card).getByLabelText('Budget max (€)')
    const surface = within(card).getByLabelText('Surface min (m²)')
    await userEvent.type(budget, '0')
    await userEvent.type(surface, '200000')
    await userEvent.click(launch())
    expect(onSubmit).not.toHaveBeenCalled()
    expect(budget).toHaveAttribute('aria-invalid', 'true')
    expect(budget).toHaveAccessibleDescription('Un montant de 1 à 50 000 000 €.')
    expect(surface).toHaveAttribute('aria-invalid', 'true')
    expect(surface).toHaveAccessibleDescription('Une surface de 1 à 100 000 m².')
    expect(budget).toHaveFocus()
    await userEvent.clear(budget)
    await userEvent.type(budget, '150000')
    await userEvent.click(launch())
    expect(surface).toHaveFocus()
  })

  it('once answered, no longer says what was wrong', async () => {
    const onSubmit = vi.fn()
    const { rerender } = render(<SearchFormBlockView block={BLOCK} onSubmit={onSubmit} />)
    const rooms = screen.getByLabelText('Pièces min')
    await userEvent.type(rooms, '2,5')
    await userEvent.click(launch())
    expect(rooms).toHaveAccessibleDescription('Un nombre entier de pièces, de 1 à 20.')
    rerender(<SearchFormBlockView block={BLOCK} onSubmit={onSubmit} sent={null} />)
    expect(rooms).not.toHaveAttribute('aria-invalid')
    expect(rooms.closest('label')).toHaveTextContent(/^Pièces min$/)
  })

  it('asks for at least one criterion', async () => {
    const { onSubmit } = draw({}, { ...BLOCK, values: {} })
    await userEvent.click(launch())
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByRole('status')).toHaveTextContent('Remplissez au moins un critère.')
    await userEvent.type(screen.getByLabelText('Commune ou zone'), 'L')
    expect(screen.getByRole('status')).toHaveTextContent('')
  })

  it('waits while an answer is being written', async () => {
    const { onSubmit } = draw({ busy: true })
    expect(launch()).toBeDisabled()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('cannot send without a conversation to send to', () => {
    render(<SearchFormBlockView block={BLOCK} />)
    expect(launch()).toBeDisabled()
  })

  it('once sent, shows what was sent and can no longer change', async () => {
    const sent: SearchCriteria = { property_type: 'house', place: 'Colmar', rooms_min: 4 }
    const { card, onSubmit } = draw({ sent })
    expect(within(card).getByRole('radio', { name: 'Maison' })).toBeChecked()
    expect(within(card).getByLabelText('Commune ou zone')).toHaveValue('Colmar')
    expect(within(card).getByLabelText('Commune ou zone')).toBeDisabled()
    expect(within(card).getByLabelText('Pièces min')).toHaveValue('4')
    expect(within(card).getByRole('radio', { name: 'Achat' })).toBeDisabled()
    expect(within(card).queryByRole('button')).toBeNull()
    expect(within(card).getByRole('status')).toHaveTextContent('Recherche envoyée')
    await userEvent.click(within(card).getByRole('radio', { name: 'Achat' }))
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('answered by a typed message, it closes on what it proposed', () => {
    const { card } = draw({ sent: null })
    expect(within(card).getByRole('radio', { name: 'Appartement' })).toBeChecked()
    expect(within(card).getByLabelText('Commune ou zone')).toBeDisabled()
    expect(within(card).queryByRole('button')).toBeNull()
    expect(within(card).getByRole('status')).toHaveTextContent('Vous avez répondu par un message.')
  })
})

const at = 1_700_000_000

function message(id: number, role: string, extra: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id,
    role,
    content: '',
    tools: [],
    blocks: [],
    documents: [],
    stopped: false,
    created_at: at + id,
    ...extra,
  }
}

function conversation(
  messages: ChatMessage[],
  extra: Partial<Parameters<typeof Messages>[0]> = {},
) {
  render(
    <MemoryRouter>
      <Messages messages={messages} live={null} onOpenRight={() => {}} {...extra} />
    </MemoryRouter>,
  )
}

describe('Messages and the search form', () => {
  const asked = message(1, 'user', { content: 'Cherche-moi un appart' })
  const shown = message(2, 'assistant', {
    content: 'Précisez votre recherche.',
    blocks: [BLOCK as unknown as Record<string, unknown>],
  })

  it('an answered form shows the criteria of the message after it', () => {
    const sent = { place: 'Mulhouse', property_type: 'apartment' as const }
    conversation([
      asked,
      shown,
      message(3, 'user', { content: 'Appartement · Mulhouse', search_form: sent }),
    ])
    const card = screen.getByRole('region', { name: 'Votre appartement' })
    expect(within(card).getByLabelText('Commune ou zone')).toHaveValue('Mulhouse')
    expect(within(card).getByRole('status')).toHaveTextContent('Recherche envoyée')
    expect(screen.getByText('Appartement · Mulhouse')).toBeInTheDocument()
  })

  it('a form followed by a typed message is closed', () => {
    conversation([asked, shown, message(3, 'user', { content: 'à Lyon' })])
    expect(screen.getByRole('status')).toHaveTextContent('Vous avez répondu par un message.')
  })

  it('the last form waits for its answer, and sends it', async () => {
    const onSearch = vi.fn()
    conversation([asked, shown], { onSearch })
    await userEvent.type(screen.getByLabelText('Commune ou zone'), 'Lyon')
    await userEvent.click(launch())
    expect(onSearch).toHaveBeenCalledWith('Appartement · Lyon', {
      property_type: 'apartment',
      place: 'Lyon',
    })
  })

  it('while its answer is on its way, the form is closed on what was sent', () => {
    const form = { place: 'Lyon' }
    conversation([asked, shown], {
      busy: true,
      live: {
        question: 'Lyon',
        documents: [],
        form,
        baseline: 2,
        finished: false,
        lost: false,
        started: at,
        text: '',
        tools: [],
        blocks: [],
        error: null,
      },
    })
    const card = screen.getByRole('region', { name: 'Votre appartement' })
    expect(within(card).getByLabelText('Commune ou zone')).toHaveValue('Lyon')
    expect(within(card).getByRole('status')).toHaveTextContent('Recherche envoyée')
  })

  it('a form being streamed cannot be sent before its answer is stored', () => {
    conversation([asked], {
      onSearch: vi.fn(),
      live: {
        question: 'x',
        documents: [],
        baseline: 1,
        finished: false,
        lost: false,
        started: at,
        text: 'Précisez.',
        tools: [],
        blocks: [BLOCK],
        error: null,
      },
    })
    expect(launch()).toBeDisabled()
  })
})

describe('ChatPage and the search form', () => {
  const CHAT = {
    id: 'c'.repeat(32),
    title: 'Cherche-moi un appart',
    model: null,
    council_model: null,
    agent_id: null,
    created_at: 1,
    updated_at: 1,
  }

  it('waits for an answer written while the page was closed', async () => {
    stubApi({
      'GET /api/v1/assistant/models': () => ({
        body: { models: [], council_default: null, problems: [] },
      }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({
        body: {
          chat: CHAT,
          pending: { status: 'running', created_at: 1, started_at: 1 },
          messages: [
            message(1, 'user', { content: 'Cherche-moi un appart' }),
            message(2, 'assistant', {
              content: 'Précisez votre recherche.',
              blocks: [BLOCK as unknown as Record<string, unknown>],
            }),
          ],
        },
      }),
    })
    renderPage(<ChatPage />, { path: `/chat/${CHAT.id}`, route: '/chat/:id' })
    const card = await screen.findByRole('region', { name: 'Votre appartement' })
    expect(within(card).getByRole('button', { name: 'Lancer la recherche' })).toBeDisabled()
  })

  it('sends the line and the criteria, then shows the card as sent', async () => {
    let stored: ChatMessage[] = [
      message(1, 'user', { content: 'Cherche-moi un appart' }),
      {
        ...message(2, 'assistant', { content: 'Précisez votre recherche.' }),
        blocks: [BLOCK as unknown as Record<string, unknown>],
      },
    ]
    const criteria = { property_type: 'apartment', place: 'Mulhouse', budget_max: 150000 }
    const line = summary(criteria as SearchCriteria)
    stubApi({
      'GET /api/v1/assistant/models': () => ({
        body: {
          models: [
            {
              id: 'l/r',
              label: 'Rapide',
              provider: 'l',
              tools: true,
              default: true,
              price_level: 1,
            },
          ],
          council_default: null,
          problems: [],
        },
      }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: stored } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async (_u, req) => {
        expect(await req.json()).toEqual({
          text: line,
          model: null,
          document_ids: [],
          search_form: criteria,
        })
        stored = [
          ...stored,
          message(3, 'user', { content: line, search_form: criteria as SearchCriteria }),
          message(4, 'assistant', { content: 'Voici les annonces.' }),
        ]
        return {
          sse: [
            ['token', { text: 'Voici les annonces.' }],
            ['done', { text: '' }],
          ],
        }
      },
    })
    renderPage(<ChatPage />, { path: `/chat/${CHAT.id}`, route: '/chat/:id' })
    const card = await screen.findByRole('region', { name: 'Votre appartement' })
    await userEvent.type(within(card).getByLabelText('Commune ou zone'), 'Mulhouse')
    await userEvent.type(within(card).getByLabelText('Budget max (€)'), '150000')
    await userEvent.click(within(card).getByRole('button', { name: 'Lancer la recherche' }))
    expect(await screen.findByText('Voici les annonces.')).toBeInTheDocument()
    await waitFor(() =>
      expect(within(card).getByRole('status')).toHaveTextContent('Recherche envoyée'),
    )
    expect(within(card).getByLabelText('Commune ou zone')).toBeDisabled()
    // The line as written, its narrow spaces included.
    expect(screen.getByText(line, { normalizer: (t) => t })).toBeInTheDocument()
  })
})
