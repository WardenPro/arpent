import { QueryClient } from '@tanstack/react-query'
import { createEvent, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import { useChat, type CashflowBlock, type CashflowItem } from '../../api/chats'
import type { ChatDetail } from '../../api/client'
import { FREE_ME, holdReplies, ME, renderPage, sent, stubApi } from '../../test/utils'
import { CashflowBlockView } from './CashflowBlockView'
import { CashflowEditor } from './CashflowEditor'
import { draftOf, figuresOf, problemOf } from './cashflowDraft'
import { Messages } from './Messages'

const CHAT = 'c'.repeat(32)
const CARD = `/api/v1/chats/${CHAT}/messages/7/blocks/1/items/0`

function item(after: number, extra: Partial<CashflowItem> = {}): CashflowItem {
  return {
    label: 'F2 rue Danseuse',
    listing_id: null,
    price: 44500,
    monthly: {
      rent: 460,
      rent_collected: 409,
      owner_costs: 74,
      loan_payment: 229,
      cashflow_before_tax: 106,
      income_tax: 135,
      cashflow_after_tax: after,
    },
    annual: { cashflow_before_tax: 1274, cashflow_after_tax: after * 12, income_tax: 1622 },
    owner_costs_detail: {
      property_tax: 460,
      co_ownership: 0,
      insurance: 150,
      management: 0,
      maintenance: 276,
    },
    loan: { amount: 43826, monthly_payment: 229, rate_pct: 3.45, years: 25 },
    yields: { gross_pct: 12.4, net_pct: 8.41, net_after_tax_pct: 5 },
    assumptions: ['Taxe foncière 460 € par an (hypothèse par défaut).'],
    warnings: [],
    inputs: { price: 44500, rent_monthly: 460 },
    figures: {
      price: 44500,
      rent_monthly: 460,
      rent_charges_monthly: 0,
      units: 1,
      property_tax_annual: 460,
      co_ownership_annual: 0,
      insurance_annual: 150,
      maintenance_pct: 5,
      management_pct: 0,
      vacancy_months: 1,
      unpaid_pct: 3,
      furniture_cost: 0,
      down_payment: 4450,
      monthly_payment: 229,
      tax_regime: 'micro_foncier',
      tax_bracket_pct: 30,
      years: 25,
      rate_pct: 3.45,
      new_build: false,
      property_type: 'apartment',
    },
    ...extra,
  }
}

function card(first: CashflowItem, assumptions = ['Vacance 1 mois par an.']): CashflowBlock {
  return {
    type: 'cashflow',
    title: 'Cash-flow du F2',
    regime: 'location nue, micro-foncier (abattement 30 %)',
    terms: { years: 25 },
    items: [first],
    assumptions,
    warnings: [],
  }
}

const ASSISTANTS = card(item(-29))
const EDITED = card(
  item(-90, {
    edited: { price: 44500, rent_monthly: 460, property_tax_annual: 1200, years: 25 },
    changes: ['taxe foncière 1 200 €/an (au lieu de 460 €/an par défaut)'],
    assumptions: ['Taxe foncière 1 200 € par an.'],
  }),
  ['Vacance 0 mois par an.'],
)

function chat(block: CashflowBlock): ChatDetail {
  return {
    chat: { id: CHAT, title: 'T', created_at: 1, updated_at: 1, pending: false },
    messages: [
      {
        id: 6,
        role: 'user',
        content: 'cash-flow ?',
        tools: [],
        blocks: [],
        documents: [],
        stopped: false,
        created_at: 1,
      },
      {
        id: 7,
        role: 'assistant',
        content: 'Le voici.',
        tools: [],
        blocks: [
          { type: 'listings', title: 'Annonces', listing_ids: [] },
          block as unknown as Record<string, unknown>,
        ],
        documents: [],
        stopped: false,
        created_at: 2,
      },
    ],
  }
}

function Page() {
  const found = useChat(CHAT)
  if (!found.data) return null
  return (
    <Messages chatId={CHAT} messages={found.data.messages} live={null} onOpenRight={() => {}} />
  )
}

function open(block: CashflowBlock = ASSISTANTS, routes = {}, me = ME) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], me)
  const spy = stubApi({
    [`GET /api/v1/chats/${CHAT}`]: () => ({ body: chat(block) }),
    '/api/v1/listings/cards': () => ({ body: [] }),
    ...routes,
  })
  renderPage(<Page />, { client })
  return spy
}

async function form(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: /Modifier/ }))
  return screen.getByRole('form', { name: 'Chiffres de F2 rue Danseuse' })
}

const writes = (spy: ReturnType<typeof stubApi>) =>
  sent(spy).filter((r) => r.startsWith('PUT') || r.startsWith('DELETE'))

async function body(spy: ReturnType<typeof stubApi>, n: number): Promise<unknown> {
  const req = spy.mock.calls.filter(([r]) => (r as Request).method === 'PUT')[n]?.[0] as Request
  return req.clone().json()
}

describe('the cash-flow card, changed by the person', () => {
  it('is a subscriber’s: a free account sees a padlock where the button is', async () => {
    open(ASSISTANTS, {}, FREE_ME)
    expect(
      await screen.findByRole('link', { name: 'Modifier les chiffres, réservé aux abonnés' }),
    ).toHaveAttribute('href', '/tarifs')
    expect(screen.queryByRole('button', { name: /Modifier/ })).toBeNull()
    expect(screen.getByRole('button', { name: /Détails/ })).toBeEnabled()
  })

  it('opens the figures it was computed from, the defaults marked so', async () => {
    const user = userEvent.setup()
    open()
    const button = await screen.findByRole('button', { name: /Modifier/ })
    expect(button).toHaveAttribute('aria-expanded', 'false')
    const fields = await form(user)
    expect(button).toHaveAttribute('aria-expanded', 'true')
    expect(button).toHaveAttribute('aria-controls', fields.id)
    expect(within(fields).getByRole('spinbutton', { name: 'Prix (€)' })).toHaveValue(44500)
    expect(within(fields).getByRole('spinbutton', { name: 'Loyer (€/mois)' })).toHaveValue(460)
    expect(within(fields).getByRole('spinbutton', { name: 'Durée (ans)' })).toHaveValue(25)
    const tax = within(fields).getByRole('spinbutton', { name: 'Taxe foncière (€/an) par défaut' })
    expect(tax).toHaveValue(null)
    expect(tax).toHaveAttribute('placeholder', '460')
    expect(
      within(fields).getByRole('spinbutton', { name: 'Mensualité du crédit (€/mois) calculée' }),
    ).toHaveAttribute('placeholder', '229')
    expect(
      within(fields).getByRole('spinbutton', { name: 'Taux (% par an) indicatif' }),
    ).toHaveAttribute('placeholder', '3,45')
    expect(within(fields).getByRole('combobox', { name: 'Régime fiscal' })).toHaveDisplayValue(
      'Par défaut : Location nue, micro-foncier',
    )
    expect(
      within(fields).getByRole('combobox', { name: 'Tranche d’imposition' }),
    ).toHaveDisplayValue('Par défaut : 30 %')
    expect(within(fields).getByRole('checkbox', { name: /Logement neuf/ })).not.toBeChecked()
    // Nothing is sent for figures the card already shows.
    await new Promise((r) => setTimeout(r, 500))
    expect(screen.queryByRole('button', { name: /Revenir/ })).toBeNull()
    await user.click(button)
    expect(screen.queryByRole('form')).toBeNull()
  })

  it('computes again on the server and keeps the figures, for the assistant too', async () => {
    const user = userEvent.setup()
    const spy = open(ASSISTANTS, { [`PUT ${CARD}`]: () => ({ body: EDITED }) })
    const fields = await form(user)
    await user.type(within(fields).getByRole('spinbutton', { name: /Taxe foncière/ }), '1200')
    await screen.findByText('Carte recalculée : l’assistant lira vos chiffres.')
    expect(writes(spy)).toEqual([`PUT ${CARD}`]) // once, after the typing
    expect(await body(spy, 0)).toEqual({
      price: 44500,
      rent_monthly: 460,
      property_tax_annual: 1200,
      years: 25,
    })
    const property = screen.getByRole('article', { name: 'F2 rue Danseuse' })
    expect(within(property).getByText('Calculé avec vos chiffres.')).toBeInTheDocument()
    expect(within(property).getByText('−90 €')).toBeInTheDocument()
    await user.click(within(property).getByRole('button', { name: /^Détails/ }))
    expect(screen.queryByRole('form')).toBeNull() // one panel at a time
    expect(within(property).getByRole('list', { name: 'Vos chiffres' })).toHaveTextContent(
      'taxe foncière 1 200 €/an (au lieu de 460 €/an par défaut)',
    )
    // The shared assumptions follow the card the server sent back.
    expect(screen.getByText('Vacance 0 mois par an.')).toBeInTheDocument()
    expect(screen.queryByText('Vacance 1 mois par an.')).toBeNull()
  })

  it('goes back to the assistant’s figures', async () => {
    const user = userEvent.setup()
    const slow = holdReplies()
    const spy = open(EDITED, { [`DELETE ${CARD}`]: slow.reply(ASSISTANTS) })
    const fields = await form(user)
    const tax = within(fields).getByRole('spinbutton', { name: /Taxe foncière/ })
    expect(tax).toHaveValue(1200) // the person's, kept
    await user.click(screen.getByRole('button', { name: 'Revenir au calcul de l’assistant' }))
    expect(within(fields).getByRole('status')).toHaveTextContent('Recalcul…')
    slow.release()
    await waitFor(() => expect(screen.queryByText('Calculé avec vos chiffres.')).toBeNull())
    expect(within(fields).getByRole('status')).toBeEmptyDOMElement()
    expect(within(fields).getByRole('spinbutton', { name: 'Prix (€)' })).toHaveValue(44500)
    expect(writes(spy)).toEqual([`DELETE ${CARD}`])
    expect(tax).toHaveValue(null)
    expect(screen.queryByRole('button', { name: /Revenir/ })).toBeNull()
    await new Promise((r) => setTimeout(r, 500))
    await user.click(screen.getByRole('button', { name: /^Détails/ }))
    expect(screen.getByText('Vacance 1 mois par an.')).toBeInTheDocument()
    expect(writes(spy)).toEqual([`DELETE ${CARD}`]) // the reset is not sent again as a change
  })

  it('sends a change even when the form is closed before the pause', async () => {
    const user = userEvent.setup()
    const spy = open(ASSISTANTS, { [`PUT ${CARD}`]: () => ({ body: EDITED }) })
    const fields = await form(user)
    fireEvent.change(within(fields).getByRole('spinbutton', { name: /Taxe foncière/ }), {
      target: { value: '1200' },
    })
    await user.click(screen.getByRole('button', { name: /^Détails/ }))
    await screen.findByText('Calculé avec vos chiffres.')
    expect(writes(spy)).toEqual([`PUT ${CARD}`])
    expect(await body(spy, 0)).toMatchObject({ property_tax_annual: 1200 })
  })

  it('sends no figure missing its price when closed', async () => {
    const user = userEvent.setup()
    const spy = open()
    const fields = await form(user)
    fireEvent.change(within(fields).getByRole('spinbutton', { name: 'Prix (€)' }), {
      target: { value: '' },
    })
    await user.click(screen.getByRole('button', { name: /^Fermer/ }))
    expect(screen.queryByRole('form')).toBeNull()
    expect(writes(spy)).toEqual([])
  })

  it('shows few figures first, the others folded', async () => {
    const user = userEvent.setup()
    open()
    const fields = await form(user)
    const first = within(fields)
      .getAllByRole('spinbutton')
      .filter((box) => !box.closest('details'))
    expect(first.map((box) => box.closest('label')?.firstChild?.textContent)).toEqual([
      'Prix (€)',
      'Loyer (€/mois)',
      'Travaux à l’achat (€)',
      'Apport (€)',
    ])
    expect(fields.querySelectorAll('details[open]')).toHaveLength(0)
    expect(
      within(fields)
        .getAllByText(/./, { selector: 'summary' })
        .map((s) => s.textContent),
    ).toEqual(['Autres réglages'])
    expect(
      [...fields.querySelectorAll('fieldset')].map((f) => f.querySelector('legend')?.textContent),
    ).toEqual([undefined, 'Le bien', 'Charges du propriétaire', 'Crédit et impôt'])
  })

  it('says why the server refused a figure, and keeps the card', async () => {
    const user = userEvent.setup()
    open(ASSISTANTS, {
      [`PUT ${CARD}`]: () => ({ status: 400, body: { detail: 'vacance entre 0 et 12' } }),
    })
    const fields = await form(user)
    await user.type(within(fields).getByRole('spinbutton', { name: /Vacance/ }), '13')
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Chiffres refusés : vacance entre 0 et 12',
    )
    expect(screen.queryByText('Calculé avec vos chiffres.')).toBeNull()
  })

  it('sends nothing without a price and a rent', async () => {
    const user = userEvent.setup()
    const spy = open()
    const fields = await form(user)
    const price = within(fields).getByRole('spinbutton', { name: 'Prix (€)' })
    await user.clear(price)
    expect(price).toHaveAttribute('aria-invalid', 'true')
    expect(price).toHaveAccessibleDescription('Prix et loyer : des montants positifs, en euros.')
    await new Promise((r) => setTimeout(r, 500))
    expect(writes(spy)).toEqual([])
  })

  it('shows the last change sent, not an earlier answer arriving late', async () => {
    const user = userEvent.setup()
    const slow = holdReplies()
    let calls = 0
    const late = card(item(-500))
    open(ASSISTANTS, {
      [`PUT ${CARD}`]: () => (++calls === 1 ? slow.reply(late)() : { body: EDITED }),
    })
    const fields = await form(user)
    const tax = within(fields).getByRole('spinbutton', { name: /Taxe foncière/ })
    await user.type(tax, '9')
    await waitFor(() => expect(calls).toBe(1))
    await user.type(tax, '00')
    await screen.findByText('Calculé avec vos chiffres.')
    slow.release()
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.queryByText(/−500/)).toBeNull()
  })

  it('keeps the card sent back in its own answer only', async () => {
    const user = userEvent.setup()
    const two = chat(ASSISTANTS)
    const [question, answer] = two.messages
    const other = card({ ...item(-29), label: 'Autre bien' })
    two.messages = [
      question!,
      answer!,
      { ...question!, id: 8 },
      {
        ...answer!,
        id: 9,
        blocks: [answer!.blocks[0]!, other as unknown as Record<string, unknown>],
      },
    ]
    stubApi({
      [`GET /api/v1/chats/${CHAT}`]: () => ({ body: two }),
      '/api/v1/listings/cards': () => ({ body: [] }),
      [`PUT ${CARD}`]: () => ({ body: EDITED }),
    })
    renderPage(<Page />)
    await user.click(
      await screen.findByRole('button', { name: 'Modifier les chiffres de F2 rue Danseuse' }),
    )
    const fields = screen.getByRole('form', { name: 'Chiffres de F2 rue Danseuse' })
    await user.type(within(fields).getByRole('spinbutton', { name: /Taxe foncière/ }), '1200')
    await screen.findByText('Calculé avec vos chiffres.')
    expect(screen.getByRole('article', { name: 'Autre bien' })).toBeInTheDocument()
    expect(screen.getAllByText('Calculé avec vos chiffres.')).toHaveLength(1)
  })

  it('says « Fermer » once open, and nothing changed for no change', async () => {
    const user = userEvent.setup()
    open(card(item(-29, { changes: [] })))
    await form(user)
    expect(screen.getByRole('button', { name: /Fermer/ })).toHaveAccessibleName(
      'Fermer les chiffres de F2 rue Danseuse',
    )
    expect(screen.queryByText('Calculé avec vos chiffres.')).toBeNull()
  })

  it('is only shown for a card being streamed, or stored before its figures were kept', () => {
    const old = card(item(-29, { inputs: undefined }))
    const half = { ...ASSISTANTS, items: [item(-29), item(-30, { inputs: undefined })] }
    render(
      <MemoryRouter>
        <CashflowBlockView block={{ ...ASSISTANTS, place: { message: 7, index: 1 } }} />
        <CashflowBlockView block={{ ...old, title: 'Ancienne' }} chatId={CHAT} />
        <CashflowBlockView block={{ ...half, place: { message: 7, index: 1 } }} chatId={CHAT} />
      </MemoryRouter>,
    )
    expect(screen.queryByRole('button', { name: /Modifier/ })).toBeNull()
  })
})

const LOTS = [
  {
    kind: 'logement' as const,
    label: 'T2',
    rent_monthly: 300,
    source: 'annonce',
    quote: 'T2 loué 300 € HC',
  },
  { kind: 'garage' as const, rent_monthly: 50, charges_monthly: 5, source: 'estime' },
]
const BUILDING = card(
  item(-29, {
    inputs: { price: 120000, lots: LOTS, insee: '68224', works_cost: 9000 },
    property_tax_estimate: { commune: 'Mulhouse', insee: '68224', year: 2025 },
    figures: { ...item(-29).figures, units: 2, rent_monthly: 355, property_type: 'building' },
  }),
)

describe('a property let by lots, changed by the person', () => {
  it('shows each lot instead of the rent, and the figures kept from the assistant', async () => {
    const user = userEvent.setup()
    open(BUILDING)
    const fields = await form(user)
    expect(within(fields).queryByRole('spinbutton', { name: /^Loyer \(/ })).toBeNull()
    expect(within(fields).queryByRole('spinbutton', { name: /charges comprises/ })).toBeNull()
    expect(within(fields).getByText('Loyers par lot (2)')).toBeVisible()
    const first = within(fields).getByRole('listitem', { name: 'Lot 1' })
    expect(within(first).getByRole('combobox', { name: 'Nature' })).toHaveDisplayValue('Logement')
    expect(within(first).getByRole('textbox', { name: 'Libellé' })).toHaveValue('T2')
    expect(within(first).getByRole('spinbutton', { name: /Loyer hors charges/ })).toHaveValue(300)
    const second = within(fields).getByRole('listitem', { name: 'Lot 2' })
    expect(within(second).getByRole('textbox', { name: 'Libellé' })).toHaveValue('')
    expect(within(second).getByRole('spinbutton', { name: /Charges en plus/ })).toHaveValue(5)
    expect(within(fields).getByText(/devient le vôtre/)).toBeInTheDocument()
    expect(within(fields).getByRole('textbox', { name: 'Commune (code INSEE)' })).toHaveValue(
      '68224',
    )
    expect(within(fields).getByRole('spinbutton', { name: /Travaux/ })).toHaveValue(9000)
    expect(
      within(fields).getByRole('spinbutton', { name: 'Taxe foncière (€/an) estimée (commune)' }),
    ).toHaveValue(null)
    expect(
      within(fields).getByRole('spinbutton', {
        name: 'Logements (immeuble entier) selon les lots',
      }),
    ).toHaveAttribute('placeholder', '2')
    expect(within(fields).getByRole('combobox', { name: 'Type de bien' })).toHaveDisplayValue(
      'Par défaut : Immeuble',
    )
    expect(within(fields).getByRole('checkbox', { name: /Travaux financés/ })).toBeChecked()
    expect(within(fields).getByRole('spinbutton', { name: 'Assurance (€/an) par défaut' })).toBe(
      within(fields).getByRole('spinbutton', { name: /^Assurance/ }),
    )
    expect(options(within(first).getByRole('combobox', { name: 'Nature' }))).toEqual([
      ['logement', 'Logement'],
      ['garage', 'Garage'],
      ['local', 'Local'],
      ['autre', 'Autre'],
    ])
  })

  it('sends the lots without where they come from: the server says it', async () => {
    const user = userEvent.setup()
    const spy = open(BUILDING, { [`PUT ${CARD}`]: () => ({ body: BUILDING }) })
    const fields = await form(user)
    const first = within(fields).getByRole('listitem', { name: 'Lot 1' })
    const rent = within(first).getByRole('spinbutton', { name: /Loyer hors charges/ })
    await user.clear(rent)
    await user.type(rent, '320')
    await screen.findByText('Carte recalculée : l’assistant lira vos chiffres.')
    expect(await body(spy, 0)).toEqual({
      price: 120000,
      insee: '68224',
      works_cost: 9000,
      years: 25,
      lots: [
        { kind: 'logement', label: 'T2', rent_monthly: 320 },
        { kind: 'garage', rent_monthly: 50, charges_monthly: 5 },
      ],
    })
  })

  it('takes a lot out, adds one, and waits for its rent', async () => {
    const user = userEvent.setup()
    const spy = open(BUILDING, { [`PUT ${CARD}`]: () => ({ body: BUILDING }) })
    const fields = await form(user)
    await user.click(within(fields).getByRole('button', { name: 'Retirer le lot 1' }))
    expect(within(fields).queryByRole('listitem', { name: 'Lot 2' })).toBeNull()
    await user.click(within(fields).getByRole('button', { name: 'Ajouter un lot' }))
    const added = within(fields).getByRole('listitem', { name: 'Lot 2' })
    expect(within(added).getByRole('combobox', { name: 'Nature' })).toHaveDisplayValue('Logement')
    expect(within(added).getByRole('textbox', { name: 'Libellé' })).toHaveValue('')
    expect(within(added).getByRole('spinbutton', { name: /Charges en plus/ })).toHaveValue(null)
    const rent = within(added).getByRole('spinbutton', { name: /Loyer hors charges/ })
    expect(rent).toHaveAttribute('aria-invalid', 'true')
    expect(rent).toHaveAccessibleDescription('Chaque lot : un loyer positif, en euros.')
    await new Promise((r) => setTimeout(r, 500))
    expect(writes(spy)).toEqual([])
    await user.type(rent, '400')
    await screen.findByText('Carte recalculée : l’assistant lira vos chiffres.')
    expect(rent).not.toHaveAttribute('aria-invalid')
    // A new lot is a dwelling, without label nor charges until some are typed.
    expect(((await body(spy, 0)) as { lots: object[] }).lots).toEqual([
      { kind: 'garage', rent_monthly: 50, charges_monthly: 5 },
      { kind: 'logement', rent_monthly: 400 },
    ])
    await user.selectOptions(within(added).getByRole('combobox', { name: 'Nature' }), 'Local')
    await user.type(within(added).getByRole('textbox', { name: 'Libellé' }), 'Boutique')
    await user.type(within(added).getByRole('spinbutton', { name: /Charges en plus/ }), '25')
    await waitFor(() => expect(writes(spy)).toHaveLength(2))
    expect(await body(spy, 1)).toMatchObject({
      lots: [
        { kind: 'garage', rent_monthly: 50, charges_monthly: 5 },
        { kind: 'local', label: 'Boutique', rent_monthly: 400, charges_monthly: 25 },
      ],
    })
  })

  it('sends the type, the commune and the works as the person sets them', async () => {
    const user = userEvent.setup()
    const spy = open(ASSISTANTS, { [`PUT ${CARD}`]: () => ({ body: ASSISTANTS }) })
    const fields = await form(user)
    expect(within(fields).queryByRole('list')).toBeNull() // a single rent: no lots
    await user.selectOptions(
      within(fields).getByRole('combobox', { name: 'Type de bien' }),
      'Maison',
    )
    await user.click(within(fields).getByRole('checkbox', { name: /Travaux financés/ }))
    const insee = within(fields).getByRole('textbox', { name: 'Commune (code INSEE)' })
    await user.type(insee, '6822')
    expect(insee).toHaveAccessibleDescription('Code INSEE : cinq caractères, comme 68224 ou 2A004.')
    await new Promise((r) => setTimeout(r, 500))
    expect(writes(spy)).toEqual([])
    await user.type(insee, '4')
    await screen.findByText('Carte recalculée : l’assistant lira vos chiffres.')
    expect(await body(spy, 0)).toEqual({
      price: 44500,
      rent_monthly: 460,
      years: 25,
      property_type: 'house',
      insee: '68224',
      works_financed: false,
    })
  })
})

const options = (select: HTMLElement) =>
  Array.from((select as HTMLSelectElement).options).map((o) => [o.value, o.text])

describe('the form, field by field', () => {
  it('names every figure with its unit, and offers every choice', async () => {
    const user = userEvent.setup()
    open()
    const fields = await form(user)
    const names = [
      'Prix (€)',
      'Loyer (€/mois)',
      'Travaux à l’achat (€) par défaut',
      'Apport (€) par défaut',
      'Dont charges comprises (€/mois) par défaut',
      'Prime du meublé (%) sans effet, état inconnu',
      'Logements (immeuble entier) par défaut',
      'Surface habitable (m²) facultative',
      'Taxe foncière (€/an) par défaut',
      'Copropriété non récupérable (€/an) par défaut',
      'Assurance (€/an) par défaut',
      'Entretien (% des loyers) par défaut',
      'Gestion (% des loyers) par défaut',
      'Vacance (mois par an) par défaut',
      'Impayés (% des loyers) par défaut',
      'Mobilier (meublé) (€) par défaut',
      'Mensualité du crédit (€/mois) calculée',
      'Durée (ans)',
      'Taux (% par an) indicatif',
    ]
    const boxes = within(fields).getAllByRole('spinbutton')
    expect(boxes).toHaveLength(names.length)
    boxes.forEach((box, n) => expect(box).toHaveAccessibleName(names[n]))
    expect(options(within(fields).getByRole('combobox', { name: 'Régime fiscal' }))).toEqual([
      ['', 'Par défaut : Location nue, micro-foncier'],
      ['micro_foncier', 'Location nue, micro-foncier'],
      ['reel', 'Location nue, réel'],
      ['lmnp_micro', 'Meublé LMNP, micro-BIC'],
      ['lmnp_reel', 'Meublé LMNP, réel'],
    ])
    expect(options(within(fields).getByRole('combobox', { name: 'Tranche d’imposition' }))).toEqual(
      [
        ['', 'Par défaut : 30 %'],
        ['0', '0 %'],
        ['11', '11 %'],
        ['30', '30 %'],
        ['41', '41 %'],
        ['45', '45 %'],
      ],
    )
    expect(options(within(fields).getByRole('combobox', { name: 'Type de bien' }))).toEqual([
      ['', 'Par défaut : Appartement'],
      ['apartment', 'Appartement'],
      ['house', 'Maison'],
      ['building', 'Immeuble'],
    ])
    expect(within(fields).getByRole('status')).toBeEmptyDOMElement()
  })

  it('sends every figure typed, under its own name', async () => {
    const user = userEvent.setup()
    const spy = open(ASSISTANTS, { [`PUT ${CARD}`]: () => ({ body: ASSISTANTS }) })
    const fields = await form(user)
    const boxes = within(fields).getAllByRole('spinbutton')
    for (const [n, box] of boxes.entries()) {
      fireEvent.change(box, { target: { value: String(n + 1) } })
    }
    await user.selectOptions(
      within(fields).getByRole('combobox', { name: 'Régime fiscal' }),
      'Meublé LMNP, réel',
    )
    await user.selectOptions(
      within(fields).getByRole('combobox', { name: 'Tranche d’imposition' }),
      '11 %',
    )
    await user.click(within(fields).getByRole('checkbox', { name: /Logement neuf/ }))
    await screen.findByText('Carte recalculée : l’assistant lira vos chiffres.')
    expect(await body(spy, 0)).toEqual({
      price: 1,
      rent_monthly: 2,
      works_cost: 3,
      down_payment: 4,
      rent_charges_monthly: 5,
      furnished_premium_pct: 6,
      units: 7,
      surface: 8,
      property_tax_annual: 9,
      co_ownership_annual: 10,
      insurance_annual: 11,
      maintenance_pct: 12,
      management_pct: 13,
      vacancy_months: 14,
      unpaid_pct: 15,
      furniture_cost: 16,
      monthly_payment: 17,
      years: 18,
      rate_pct: 19,
      tax_regime: 'lmnp_reel',
      tax_bracket_pct: 11,
      new_build: true,
    })
  })

  it('says how each default is found', async () => {
    const user = userEvent.setup()
    const figures = { ...item(-29).figures, down_payment: null, maintenance_pct: 3.333 }
    open(
      card(
        item(-29, {
          inputs: { price: 44500, rent_monthly: 460, monthly_payment: 300 },
          figures: { ...figures, tax_regime: 'reel' },
        }),
      ),
    )
    const fields = await form(user)
    const apport = within(fields).getByRole('spinbutton', {
      name: 'Apport (€) inutile avec une mensualité',
    })
    expect(apport).not.toHaveAttribute('placeholder')
    expect(within(fields).getByRole('spinbutton', { name: /^Entretien/ })).toHaveAttribute(
      'placeholder',
      '3,33',
    )
    expect(within(fields).getByRole('combobox', { name: 'Régime fiscal' })).toHaveDisplayValue(
      'Par défaut : Location nue, réel',
    )
  })

  it('says nothing it does not know of a card without its figures', async () => {
    const user = userEvent.setup()
    open(card(item(-29, { figures: undefined })))
    const fields = await form(user)
    expect(within(fields).getByRole('combobox', { name: 'Régime fiscal' })).toHaveDisplayValue(
      'Par défaut : ',
    )
    expect(within(fields).getByRole('combobox', { name: 'Type de bien' })).toHaveDisplayValue(
      'Par défaut : ',
    )
  })

  it('takes the state of the home and the premium, unknown until said', async () => {
    const user = userEvent.setup()
    const premium = {
      pct: 14,
      origin: 'national' as const,
      source: 'INSEE',
      source_url: null,
      note: null,
    }
    const known = card(
      item(-29, {
        inputs: { price: 44500, rent_monthly: 460, furnished: false },
        figures: { ...item(-29).figures, furnished: false, furnished_premium_pct: 14 },
        furnished: false,
        furnished_premium: premium,
      }),
    )
    const spy = open(ASSISTANTS, { [`PUT ${CARD}`]: () => ({ body: known }) })
    const fields = await form(user)
    const state = within(fields).getByRole('combobox', { name: 'État du logement pour ce loyer' })
    expect(options(state)).toEqual([
      ['', 'Inconnu'],
      ['true', 'Meublé'],
      ['false', 'Non meublé'],
    ])
    expect(state).toHaveValue('')
    await user.selectOptions(state, 'Non meublé')
    await screen.findByText('Carte recalculée : l’assistant lira vos chiffres.')
    expect(await body(spy, 0)).toEqual({
      price: 44500,
      rent_monthly: 460,
      years: 25,
      furnished: false,
    })
    const pct = await within(fields).findByRole('spinbutton', {
      name: 'Prime du meublé (%) moyenne nationale',
    })
    expect(pct).toHaveAttribute('placeholder', '14')

    // Out of 0–100, nothing is sent and the field says why.
    fireEvent.change(pct, { target: { value: '101' } })
    expect(pct).toHaveAttribute('aria-invalid', 'true')
    const others = within(fields)
      .getAllByRole('spinbutton')
      .filter((field) => field !== pct)
    expect(others.filter((field) => field.hasAttribute('aria-invalid'))).toEqual([])
    // The premium alone has a ceiling.
    expect(pct).toHaveAttribute('max', '100')
    expect(others.filter((field) => field.hasAttribute('max'))).toEqual([])
    expect(pct).toHaveClass('w-full', 'pointer-coarse:min-h-11')
    expect(pct).toHaveAccessibleDescription('Prime du meublé : un pourcentage de 0 à 100.')
    fireEvent.change(pct, { target: { value: '0' } })
    expect(pct).not.toHaveAttribute('aria-invalid')
    await waitFor(() => expect(writes(spy)).toHaveLength(2))
    expect(await body(spy, 1)).toMatchObject({ furnished: false, furnished_premium_pct: 0 })

    // Back to unknown: said by leaving the state out.
    await user.selectOptions(state, 'Inconnu')
    await waitFor(() => expect(writes(spy)).toHaveLength(3))
    expect(await body(spy, 2)).not.toHaveProperty('furnished')
  })

  it.each([
    ['local' as const, 'mesurée (commune)'],
    ['given' as const, 'par défaut'],
  ])('says where the default premium comes from: %s', async (origin, note) => {
    const user = userEvent.setup()
    open(
      card(
        item(-29, {
          inputs: { price: 44500, rent_monthly: 460, furnished: true },
          furnished: true,
          furnished_premium: { pct: 9, origin, source: 's', source_url: null, note: null },
        }),
      ),
    )
    const fields = await form(user)
    expect(within(fields).getByRole('combobox', { name: /^État du logement/ })).toHaveValue('true')
    expect(
      within(fields).getByRole('spinbutton', { name: `Prime du meublé (%) ${note}` }),
    ).toBeInTheDocument()
  })

  it('refuses a premium out of its range', () => {
    const draft = draftOf({ price: 1, rent_monthly: 1, furnished: true })
    expect(problemOf({ ...draft, furnished_premium_pct: '100' })).toBeNull()
    expect(problemOf({ ...draft, furnished_premium_pct: '-1' })).toBe('premium')
  })

  it('keeps a required figure required, and the form never submits', async () => {
    const user = userEvent.setup()
    open()
    const fields = await form(user)
    const rent = within(fields).getByRole('spinbutton', { name: 'Loyer (€/mois)' })
    expect(rent).toBeRequired()
    await user.clear(rent)
    expect(within(fields).getByRole('spinbutton', { name: 'Loyer (€/mois)' })).toHaveAttribute(
      'aria-invalid',
      'true',
    )
    const submit = createEvent.submit(fields)
    fireEvent(fields, submit)
    expect(submit.defaultPrevented).toBe(true)
  })

  it('says it is computing, then that it kept the figures', async () => {
    const user = userEvent.setup()
    const slow = holdReplies()
    open(ASSISTANTS, { [`PUT ${CARD}`]: slow.reply(EDITED) })
    const fields = await form(user)
    await user.type(within(fields).getByRole('spinbutton', { name: /Taxe foncière/ }), '1200')
    await waitFor(() => expect(within(fields).getByRole('status')).toHaveTextContent('Recalcul…'))
    expect(screen.queryByRole('alert')).toBeNull()
    slow.release()
    await screen.findByText('Carte recalculée : l’assistant lira vos chiffres.')
  })

  it('says why the reset was refused', async () => {
    const user = userEvent.setup()
    open(EDITED, {
      [`DELETE ${CARD}`]: () => ({ status: 409, body: { detail: 'carte non modifiable' } }),
    })
    await form(user)
    await user.click(screen.getByRole('button', { name: 'Revenir au calcul de l’assistant' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Chiffres refusés : carte non modifiable',
    )
  })

  it('drops the error of a change sent before the last one', async () => {
    const user = userEvent.setup()
    let release: () => void = () => {}
    const held = new Promise<void>((r) => {
      release = r
    })
    let calls = 0
    open(ASSISTANTS, {
      [`PUT ${CARD}`]: async () => {
        if (++calls > 1) return { body: EDITED }
        await held
        return { status: 400, body: { detail: 'trop tard' } }
      },
    })
    const fields = await form(user)
    const tax = within(fields).getByRole('spinbutton', { name: /Taxe foncière/ })
    await user.type(tax, '9')
    await waitFor(() => expect(calls).toBe(1))
    await user.type(tax, '00')
    await screen.findByText('Calculé avec vos chiffres.')
    release()
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('the form alone', () => {
  const base = item(-29)
  const terms = { years: 25 }

  it('says a refusal that is no error as such', async () => {
    const user = userEvent.setup()
    render(
      <CashflowEditor
        id="f"
        item={base}
        terms={terms}
        onSave={() => Promise.reject(new Error('non'))}
        onReset={() => Promise.reject('nope')}
      />,
    )
    await user.type(screen.getByRole('spinbutton', { name: /Vacance/ }), '2')
    expect(await screen.findByRole('alert')).toHaveTextContent('Chiffres refusés : non')
    render(
      <CashflowEditor
        id="g"
        item={{ ...base, label: 'Autre', edited: { price: 1, rent_monthly: 1 } }}
        terms={terms}
        onSave={() => Promise.resolve()}
        onReset={() => Promise.reject('nope')}
      />,
    )
    await user.click(screen.getByRole('button', { name: 'Revenir au calcul de l’assistant' }))
    expect(
      await within(screen.getByRole('form', { name: 'Chiffres de Autre' })).findByRole('alert'),
    ).toHaveTextContent('Chiffres refusés : erreur')
  })

  it('sends with the save it was last given', async () => {
    const user = userEvent.setup()
    const first: string[] = []
    const last: string[] = []
    const editor = (save: string[]) => (
      <CashflowEditor
        id="f"
        item={base}
        terms={terms}
        onSave={async () => {
          save.push('sent')
        }}
        onReset={() => Promise.resolve()}
      />
    )
    const { rerender } = render(editor(first))
    rerender(editor(last))
    await user.type(screen.getByRole('spinbutton', { name: /Vacance/ }), '2')
    await screen.findByText('Carte recalculée : l’assistant lira vos chiffres.')
    expect([first, last]).toEqual([[], ['sent']])
  })
})

describe('the form’s figures', () => {
  it('keeps what was given and leaves the rest to the defaults', () => {
    const draft = draftOf({ price: 44500, rent_monthly: 460, tax_bracket_pct: 11, units: 3 })
    expect(draft.price).toBe('44500')
    expect(draft.vacancy_months).toBe('')
    expect(draft.tax_regime).toBe('')
    expect(draft.new_build).toBe(false)
    expect(figuresOf(draft)).not.toHaveProperty('furnished')
    expect(figuresOf(draft)).toEqual({
      price: 44500,
      rent_monthly: 460,
      units: 3,
      tax_bracket_pct: 11,
    })
    expect(figuresOf({ ...draft, tax_regime: 'reel', new_build: true, unpaid_pct: '0' })).toEqual({
      price: 44500,
      rent_monthly: 460,
      units: 3,
      unpaid_pct: 0,
      tax_bracket_pct: 11,
      tax_regime: 'reel',
      new_build: true,
    })
  })

  it('has no figures without a positive price and rent', () => {
    const draft = draftOf({ price: 44500, rent_monthly: 460 })
    expect(figuresOf({ ...draft, price: '' })).toBeNull()
    expect(figuresOf({ ...draft, rent_monthly: '' })).toBeNull()
    expect(figuresOf({ ...draft, price: '0' })).toBeNull()
    expect(figuresOf({ ...draft, rent_monthly: '-5' })).toBeNull()
  })
})

describe('the form’s figures, beyond a single rent', () => {
  const draft = draftOf({
    price: 120000,
    lots: [{ kind: 'logement', label: `  ${'L'.repeat(70)} `, rent_monthly: 300 }],
    works_financed: false,
    insee: ' 2A004 ',
  })

  it('keeps the lots, the commune and works paid cash', () => {
    expect(draft.lots).toEqual([
      { kind: 'logement', label: `  ${'L'.repeat(70)} `, rent_monthly: '300', charges_monthly: '' },
    ])
    expect(draft.works_financed).toBe(false)
    expect(draftOf({ price: 1, rent_monthly: 1 })).toMatchObject({
      lots: null,
      works_financed: true,
      insee: '',
      property_type: '',
    })
    expect(figuresOf({ ...draft, rent_monthly: '900', rent_charges_monthly: '20' })).toEqual({
      price: 120000,
      lots: [{ kind: 'logement', label: 'L'.repeat(60), rent_monthly: 300 }],
      insee: '2A004',
      works_financed: false,
    })
  })

  it('says what is missing or wrong', () => {
    expect(problemOf(draft)).toBeNull()
    expect(problemOf({ ...draft, price: '' })).toBe('amounts')
    expect(problemOf({ ...draft, lots: [] })).toBe('lots')
    expect(problemOf({ ...draft, lots: [{ ...draft.lots![0]!, rent_monthly: '0' }] })).toBe('lots')
    expect(problemOf({ ...draft, insee: '2C004' })).toBe('insee')
    expect(problemOf({ ...draft, insee: '168224' })).toBe('insee')
    expect(problemOf({ ...draft, insee: '682245' })).toBe('insee')
    expect(figuresOf({ ...draft, insee: '   ' })).not.toHaveProperty('insee')
    expect(problemOf({ ...draft, insee: '   ' })).toBeNull()
    expect(figuresOf({ ...draft, insee: '6822' })).toBeNull()
    expect(problemOf(draftOf({ price: 1, rent_monthly: 0 }))).toBe('amounts')
  })
})
