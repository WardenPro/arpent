import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { holdReplies, makeAgent, renderPage, sent, stubApi } from '../../test/utils'
import { AgentsPage } from './AgentsPage'

const FONCIER = makeAgent('af', { name: 'L’Analyste foncier', initials: 'AF' })
const GENERAL = makeAgent('ag', {
  name: 'L’Agent général',
  initials: 'AG',
  tools: ['consult_agents'],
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
  models: [{ id: 'local/rapide', label: 'Rapide', provider: 'local', tools: true, default: true }],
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
  it('lists the provided agents, read-only, and the user’s own', async () => {
    stub()
    renderPage(<AgentsPage />)
    const provided = await screen.findByRole('region', { name: 'Fournis avec le site' })
    expect(await within(provided).findByText('L’Analyste foncier')).toBeInTheDocument()
    expect(within(provided).getByText('1 outils')).toBeInTheDocument()
    expect(within(provided).queryByRole('button', { name: /Modifier/ })).not.toBeInTheDocument()
    expect(
      within(provided).getByRole('link', { name: 'Discuter avec L’Analyste foncier' }),
    ).toHaveAttribute('href', `/chat?agent=${FONCIER.id}`)
    expect(within(provided).getByText('consulte jusqu’à 3 agents spécialisés')).toBeInTheDocument()
    const mine = screen.getByRole('region', { name: 'Vos agents' })
    expect(within(mine).getByText('tous les outils gratuits')).toBeInTheDocument()
  })

  it('creates an agent with chosen tools and model', async () => {
    let posted: unknown = null
    stub({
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
    renderPage(<AgentsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier Mon chasseur' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifier Mon chasseur' })
    expect(within(dialog).getByLabelText('Instructions')).toHaveValue('Cherche des T2.')
    expect(within(dialog).getByLabelText('Tous les outils gratuits')).toBeChecked()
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
  })

  it('draws cards while the agents load, then the agents', async () => {
    const hold = holdReplies()
    stub({ 'GET /api/v1/agents': hold.reply([GENERAL, FONCIER, MINE]) })
    renderPage(<AgentsPage />)
    const provided = screen.getByRole('region', { name: 'Fournis avec le site' })
    const mine = screen.getByRole('region', { name: 'Vos agents' })
    expect(within(provided).getByRole('list')).toHaveAttribute('aria-busy', 'true')
    expect(within(provided).getAllByRole('listitem', { hidden: true })).toHaveLength(6)
    expect(within(mine).getAllByRole('listitem', { hidden: true })).toHaveLength(3)
    expect(screen.queryByText('Vous n’avez pas encore créé d’agent.')).not.toBeInTheDocument()

    hold.release()
    expect(await within(provided).findByText('L’Analyste foncier')).toBeInTheDocument()
    expect(within(provided).getAllByRole('listitem', { hidden: true })).toHaveLength(2)
    expect(within(mine).getAllByRole('listitem', { hidden: true })).toHaveLength(1)
  })

  it('says when the agents cannot load', async () => {
    stub({ 'GET /api/v1/agents': () => ({ status: 503, body: {} }) })
    renderPage(<AgentsPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Les agents ne se chargent pas.')
  })
})
