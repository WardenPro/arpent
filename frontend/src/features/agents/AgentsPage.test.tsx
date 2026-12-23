import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { holdReplies, makeAgent, renderPage, sent, stubApi } from '../../test/utils'
import { AgentsPage } from './AgentsPage'

const FONCIER = makeAgent('af', {
  name: 'L’Analyste foncier',
  initials: 'AF',
  tools: ['dossier', 'list_poi_categories', 'search_cache', 'outil_inconnu'],
  instructions: 'Consignes du site.',
})
const GENERAL = makeAgent('ag', {
  name: 'L’Agent général',
  initials: 'AG',
  tools: ['consult_agents'],
  consults: true,
  examples: ['Que puis-je acheter ?'],
})
const MINE = makeAgent('mine', {
  name: 'Mon chasseur',
  system: false,
  tools: null,
  model: 'local/rapide',
  instructions: 'Cherche des T2.',
})
const TOOLS = [
  { name: 'dossier', description: 'Tout sur un lieu' },
  { name: 'search_cache', description: 'Annonces en cache' },
]
const MODELS = {
  models: [
    { id: 'local/lent', label: 'Lent', provider: 'local', tools: true, default: false },
    { id: 'local/rapide', label: 'Rapide', provider: 'local', tools: true, default: true },
  ],
  problems: [],
}

function stub(extra: Parameters<typeof stubApi>[0] = {}) {
  return stubApi({
    'GET /api/v1/agents': () => ({ body: [GENERAL, FONCIER, MINE] }),
    'GET /api/v1/assistant/tools': () => ({ body: TOOLS }),
    'GET /api/v1/assistant/models': () => ({ body: MODELS }),
    'GET /api/v1/schedules': () => ({ body: [] }),
    ...extra,
  })
}

describe('AgentsPage', () => {
  it('lists the agents and shows the first one: who it consults, questions to try', async () => {
    stub()
    renderPage(<AgentsPage />)
    const list = await screen.findByRole('navigation', { name: 'Liste des agents' })
    const provided = within(list).getByRole('region', { name: 'Fournis avec le site' })
    expect(
      await within(provided).findByRole('button', { name: 'L’Analyste foncier' }),
    ).toBeInTheDocument()
    expect(within(list).getByRole('region', { name: 'Vos agents' })).toHaveTextContent(
      'Mon chasseur',
    )
    const general = within(provided).getByRole('button', { name: 'L’Agent général' })
    expect(general).toHaveAttribute('aria-current', 'true')
    expect(
      within(provided).getByRole('button', { name: 'L’Analyste foncier' }),
    ).not.toHaveAttribute('aria-current')

    // True for a member and for an admin, whose agents may search live.
    expect(
      screen.getByText(/Seul un compte administrateur peut lui faire lancer une recherche payante/),
    ).toBeInTheDocument()

    const detail = screen.getByRole('article', { name: 'L’Agent général' })
    expect(within(detail).getByRole('heading', { name: 'Qui il consulte' })).toBeInTheDocument()
    expect(within(detail).getByRole('heading', { name: 'Essayer' })).toBeInTheDocument()
    const consulted = within(detail).getByRole('list', { name: 'Spécialistes consultés' })
    expect(
      within(consulted)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['L’Analyste foncier'])
    expect(
      within(detail).getByRole('button', { name: 'Demander : Que puis-je acheter ?' }),
    ).toBeInTheDocument()
    expect(
      within(detail).getByRole('link', { name: 'Discuter avec L’Agent général' }),
    ).toHaveAttribute('href', `/chat?agent=${GENERAL.id}`)
    expect(within(detail).queryByRole('button', { name: /Modifier/ })).not.toBeInTheDocument()
    expect(within(detail).getByText('Modèle : celui du site, par défaut')).toBeInTheDocument()
  })

  it('shows the picked agent, its sources in words, and keeps it in the address', async () => {
    stub()
    const { location } = renderPage(<AgentsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'L’Analyste foncier' }))
    expect(location.current).toBe(`/?agent=${FONCIER.id}`)
    const detail = screen.getByRole('article', { name: 'L’Analyste foncier' })
    expect(within(detail).getByRole('heading', { name: 'Ce qu’il consulte' })).toBeInTheDocument()
    // A provided agent's instructions are the site's, not shown.
    expect(within(detail).queryByText('Consignes du site.')).not.toBeInTheDocument()
    const sources = within(detail).getByRole('list', { name: 'Sources consultées' })
    // `list_*` helpers say nothing to a reader; an unknown tool keeps its name.
    expect(
      within(sources)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Dossier d’un lieu', 'Annonces en cache', 'outil_inconnu'])
    expect(within(sources).getByText('Dossier d’un lieu')).toHaveAttribute(
      'title',
      'Tout sur un lieu',
    )
    expect(within(detail).queryByRole('heading', { name: 'Essayer' })).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Mon chasseur' }))
    const mine = screen.getByRole('article', { name: 'Mon chasseur' })
    expect(within(mine).getByText('Tous les outils auxquels vous avez droit.')).toBeInTheDocument()
    expect(within(mine).getByText('Cherche des T2.')).toBeInTheDocument()
    expect(within(mine).getByText('Modèle : Rapide')).toBeInTheDocument()
  })

  it('opens on the agent the address names, with a way back on a phone', async () => {
    stub()
    const { location } = renderPage(<AgentsPage />, { path: `/?agent=${MINE.id}` })
    const article = await screen.findByRole('article', { name: 'Mon chasseur' })
    // A phone shows the agent named, not the list beside it.
    const list = screen.getByRole('navigation', { name: 'Liste des agents', hidden: true })
    expect(list).toHaveClass('hidden', 'lg:block', 'rounded-xl')
    expect(article.parentElement).not.toHaveClass('hidden')
    await userEvent.click(screen.getByRole('button', { name: 'Tous les agents' }))
    expect(location.current).toBe('/')
    // Nothing named: the first agent stands in, which a phone keeps for a tap in the list.
    const first = screen.getByRole('article', { name: 'L’Agent général' })
    expect(first.parentElement).toHaveClass('hidden', 'lg:block')
    expect(screen.getByRole('navigation', { name: 'Liste des agents' })).not.toHaveClass('hidden')
  })

  it('sends a question to try in a new conversation with the agent', async () => {
    let body: unknown = null
    stub({
      'POST /api/v1/chats': async (_u, req) => {
        body = await req.json()
        return { status: 201, body: { id: 'c1', title: '', created_at: 1, updated_at: 1 } }
      },
    })
    const { location } = renderPage(<AgentsPage />)
    await userEvent.click(
      await screen.findByRole('button', { name: 'Demander : Que puis-je acheter ?' }),
    )
    expect(body).toEqual({ agent_id: GENERAL.id })
    await vi.waitFor(() => expect(location.current).toBe('/chat/c1'))
    expect(location.state).toEqual({ send: 'Que puis-je acheter ?' })
  })

  it('says when a question to try cannot open a conversation', async () => {
    stub({ 'POST /api/v1/chats': () => ({ status: 503, body: {} }) })
    renderPage(<AgentsPage />)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await userEvent.click(
      await screen.findByRole('button', { name: 'Demander : Que puis-je acheter ?' }),
    )
    expect(await screen.findByRole('alert')).toHaveTextContent('La conversation ne s’ouvre pas.')
  })

  it('says when an agent has nothing to consult, and hides blank instructions', async () => {
    const BARE = makeAgent('bare', {
      name: 'Sans outil',
      system: false,
      tools: ['list_sites'],
      instructions: '  ',
    })
    stub({ 'GET /api/v1/agents': () => ({ body: [GENERAL, BARE] }) })
    renderPage(<AgentsPage />, { path: `/?agent=${BARE.id}` })
    const detail = await screen.findByRole('article', { name: 'Sans outil' })
    expect(within(detail).getByText('Aucun outil : il répond seul.')).toBeInTheDocument()
    expect(within(detail).queryByRole('heading', { name: 'Ses consignes' })).not.toBeInTheDocument()
  })

  it('schedules a question for the agent shown', async () => {
    stub()
    renderPage(<AgentsPage />, { path: `/?agent=${FONCIER.id}` })
    await userEvent.click(await screen.findByRole('button', { name: 'Planifier' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle planification' })
    expect(within(dialog).getByLabelText('Agent')).toHaveValue(FONCIER.id)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('saves a chosen tool list, and holds the button while it saves', async () => {
    const hold = holdReplies()
    let patch: unknown = null
    stub({
      [`PATCH /api/v1/agents/${MINE.id}`]: async (_u, req) => {
        patch = await req.json()
        return hold.reply(MINE)()
      },
    })
    renderPage(<AgentsPage />, { path: `/?agent=${MINE.id}` })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier Mon chasseur' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier Mon chasseur' })
    await userEvent.click(within(dialog).getByLabelText('Tous les outils auxquels vous avez droit'))
    await userEvent.click(await within(dialog).findByLabelText('dossier'))
    const save = within(dialog).getByRole('button', { name: 'Enregistrer' })
    await userEvent.click(save)
    expect(save).toBeDisabled()
    expect(patch).toMatchObject({ all_tools: false, tools: ['dossier'] })
    hold.release()
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('offers to create an agent when the person has none', async () => {
    stub({ 'GET /api/v1/agents': () => ({ body: [GENERAL, FONCIER] }) })
    renderPage(<AgentsPage />)
    await userEvent.click(
      await screen.findByRole('button', { name: 'Créer un agent avec vos consignes' }),
    )
    expect(screen.getByRole('dialog', { name: 'Nouvel agent' })).toBeInTheDocument()
  })

  it('creates an agent with chosen tools and model', async () => {
    let posted: unknown = null
    const spy = stub({
      'POST /api/v1/agents': async (_u, req) => {
        posted = await req.json()
        return { status: 201, body: posted }
      },
    })
    renderPage(<AgentsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Nouvel agent' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvel agent' })
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'Budget seul')
    await userEvent.type(within(dialog).getByLabelText('Instructions'), 'Calcule.')
    await userEvent.click(await within(dialog).findByLabelText('search_cache'))
    await userEvent.click(within(dialog).getByLabelText('dossier'))
    await userEvent.click(within(dialog).getByLabelText('search_cache'))
    await userEvent.selectOptions(within(dialog).getByLabelText('Modèle'), 'local/rapide')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(posted).toEqual({
      name: 'Budget seul',
      description: '',
      instructions: 'Calcule.',
      model: 'local/rapide',
      tools: ['dossier'],
    })
    // The list is asked again, with the new agent in it.
    await vi.waitFor(() =>
      expect(sent(spy).filter((r) => r === 'GET /api/v1/agents')).toHaveLength(2),
    )
  })

  it('edits, says why a save failed, and deletes', async () => {
    const patches: unknown[] = []
    const spy = stub({
      [`PATCH /api/v1/agents/${MINE.id}`]: async (_u, req) => {
        patches.push(await req.json())
        if (patches.length === 1)
          return { status: 400, body: { detail: 'outil non disponible : x' } }
        return { body: MINE }
      },
      [`DELETE /api/v1/agents/${MINE.id}`]: () => ({ status: 204 }),
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const { location } = renderPage(<AgentsPage />, { path: `/?agent=${MINE.id}` })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier Mon chasseur' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier Mon chasseur' })
    expect(within(dialog).getByLabelText('Instructions')).toHaveValue('Cherche des T2.')
    expect(within(dialog).getByLabelText('Tous les outils auxquels vous avez droit')).toBeChecked()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('outil non disponible')
    await userEvent.selectOptions(within(dialog).getByLabelText('Modèle'), '')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(patches.at(-1)).toMatchObject({
      all_tools: true,
      model: '',
    })
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer Mon chasseur' }))
    expect(sent(spy)).toContain(`DELETE /api/v1/agents/${MINE.id}`)
    await vi.waitFor(() => expect(location.current).toBe('/'))
  })

  it('draws rows and the detail while the agents load, then the agents', async () => {
    const hold = holdReplies()
    stub({ 'GET /api/v1/agents': hold.reply([GENERAL, FONCIER, MINE]) })
    renderPage(<AgentsPage />)
    const provided = screen.getByRole('region', { name: 'Fournis avec le site' })
    expect(within(provided).getByRole('list')).toHaveAttribute('aria-busy', 'true')
    expect(within(provided).getAllByRole('listitem', { hidden: true })).toHaveLength(6)
    expect(screen.queryByRole('article')).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByRole('article', { name: 'L’Agent général' })).toBeInTheDocument()
    expect(within(provided).getAllByRole('listitem')).toHaveLength(2)
  })

  it('says when the agents cannot load', async () => {
    stub({ 'GET /api/v1/agents': () => ({ status: 503, body: {} }) })
    renderPage(<AgentsPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Les agents ne se chargent pas.')
  })
})
