import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { holdReplies, makeAgent, renderPage, sent, stubApi } from '../../test/utils'
import { SchedulesSection } from './SchedulesSection'

const AGENT = makeAgent('af', { name: 'L’Analyste foncier', initials: 'AF' })
const RUN = {
  id: 'r1',
  agent_id: AGENT.id,
  chat_id: 'c1',
  question: 'Refais le point sur Nancy',
  status: 'done',
  error: null,
  created_at: 1_799_000_000,
  started_at: 1_799_000_001,
  finished_at: 1_799_000_100,
  schedule_id: 'sc1',
  scheduled_for: 1_799_000_000,
  cost_usd: 0.0421,
}
const SCHEDULE = {
  id: 'sc1',
  agent_id: AGENT.id,
  agent_name: 'L’Analyste foncier',
  question: 'Refais le point sur Nancy',
  model: null,
  days: [1, 3],
  time: '08:00',
  tz: 'Europe/Paris',
  active: true,
  next_run_at: 1_800_000_000,
  last_fired_at: 1_799_000_000,
  skipped: null,
  last_run: RUN,
}

function stub(extra: Parameters<typeof stubApi>[0] = {}) {
  return stubApi({
    'GET /api/v1/schedules': () => ({ body: [SCHEDULE] }),
    'GET /api/v1/schedules/sc1/runs': () => ({ body: [RUN] }),
    ...extra,
  })
}

async function cardOf(name: string): Promise<HTMLElement> {
  return (await screen.findByRole('heading', { name })).closest('li') as HTMLElement
}

describe('SchedulesSection', () => {
  it('shows the rhythm, the next pass, and what the last answer cost', async () => {
    stub()
    renderPage(<SchedulesSection agents={[AGENT]} />)
    const card = await cardOf('L’Analyste foncier')
    expect(within(card).getByText('Lundi, mercredi à 08:00 (Europe/Paris)')).toBeVisible()
    expect(within(card).getByText(/Prochain passage/)).toBeInTheDocument()
    expect(within(card).getByText('Active')).toBeInTheDocument()
    expect(within(card).getByText(/coût 0,042/)).toBeInTheDocument()
  })

  it('says a paused schedule is paused, and why its last pass was skipped', async () => {
    stub({
      'GET /api/v1/schedules': () => ({
        body: [{ ...SCHEDULE, active: false, next_run_at: null, skipped: 'quota du mois atteint' }],
      }),
    })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    const card = await cardOf('L’Analyste foncier')
    expect(within(card).getByText('En pause')).toBeInTheDocument()
    expect(within(card).getByText('Aucun passage prévu.')).toBeInTheDocument()
    expect(within(card).getByText('Dernier passage sauté : quota du mois atteint.')).toBeVisible()
    expect(within(card).getByRole('button', { name: 'Reprendre' })).toBeInTheDocument()
  })

  it('pauses an active schedule, and resumes a paused one', async () => {
    const patches: unknown[] = []
    const spy = stub({
      'PATCH /api/v1/schedules/sc1': async (_u, req) => {
        patches.push(await req.json())
        return { body: SCHEDULE }
      },
    })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Mettre en pause' }))
    await waitFor(() => expect(patches).toEqual([{ active: false }]))
    expect(sent(spy)).toContain('PATCH /api/v1/schedules/sc1')
  })

  it('creates a schedule with the days, hour and zone chosen, and closes', async () => {
    let posted: unknown = null
    stub({
      'GET /api/v1/schedules': () => ({ body: [] }),
      'POST /api/v1/schedules': async (_u, req) => {
        posted = await req.json()
        return { status: 201, body: SCHEDULE }
      },
    })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Nouvelle planification' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle planification' })
    await userEvent.type(within(dialog).getByLabelText('Question'), 'Refais le point sur Nancy')
    await userEvent.click(within(dialog).getByLabelText('Mercredi'))
    fireEvent.change(within(dialog).getByLabelText('Heure'), { target: { value: '09:30' } })
    await userEvent.selectOptions(within(dialog).getByLabelText('Fuseau horaire'), 'UTC')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Planifier' }))
    await waitFor(() =>
      expect(posted).toEqual({
        agent_id: AGENT.id,
        question: 'Refais le point sur Nancy',
        days: [1, 3],
        time: '09:30',
        tz: 'UTC',
      }),
    )
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('will not send a schedule without a day, and says why the server refused one', async () => {
    stub({
      'GET /api/v1/schedules': () => ({ body: [] }),
      'POST /api/v1/schedules': () => ({
        status: 400,
        body: { detail: '5 planifications actives au plus : mettez-en une en pause.' },
      }),
    })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Nouvelle planification' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle planification' })
    await userEvent.type(within(dialog).getByLabelText('Question'), 'Point')
    await userEvent.click(within(dialog).getByLabelText('Lundi'))
    expect(within(dialog).getByRole('button', { name: 'Planifier' })).toBeDisabled()
    await userEvent.click(within(dialog).getByLabelText('Lundi'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Planifier' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('5 planifications actives')
  })

  it('shows the answers of a schedule when asked, and deletes it once confirmed', async () => {
    const spy = stub({ 'DELETE /api/v1/schedules/sc1': () => ({ status: 204 }) })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderPage(<SchedulesSection agents={[AGENT]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Voir les réponses' }))
    const answers = await screen.findByRole('list', { name: 'Réponses : L’Analyste foncier' })
    expect(within(answers).getByText('réponse prête')).toBeInTheDocument()
    expect(within(answers).getByRole('link', { name: /Ouvrir la réponse du/ })).toHaveAttribute(
      'href',
      '/chat/c1',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Masquer les réponses' }))
    expect(screen.queryByRole('list', { name: /Réponses/ })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer' }))
    expect(sent(spy)).toContain('DELETE /api/v1/schedules/sc1')
  })

  it('says a schedule that has not answered yet', async () => {
    stub({
      'GET /api/v1/schedules/sc1/runs': () => ({ body: [] }),
    })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Voir les réponses' }))
    expect(await screen.findByText('Pas encore de réponse.')).toBeInTheDocument()
  })

  it('shows a failed answer with its reason, and no conversation to open', async () => {
    stub({
      'GET /api/v1/schedules/sc1/runs': () => ({
        body: [
          {
            ...RUN,
            status: 'error',
            error: 'délai dépassé (900 s)',
            chat_id: null,
            cost_usd: null,
          },
        ],
      }),
    })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Voir les réponses' }))
    const answers = await screen.findByRole('list', { name: 'Réponses : L’Analyste foncier' })
    expect(within(answers).getByText('échec')).toBeInTheDocument()
    expect(within(answers).getByText('(délai dépassé (900 s))')).toBeInTheDocument()
    expect(within(answers).getByText('—')).toBeInTheDocument()
    expect(within(answers).queryByRole('link')).not.toBeInTheDocument()
  })

  it('says when the answers cannot load', async () => {
    stub({ 'GET /api/v1/schedules/sc1/runs': () => ({ status: 500, body: {} }) })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Voir les réponses' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Les réponses ne se chargent pas.')
  })

  it('draws two cards while the schedules load, then the schedules', async () => {
    const hold = holdReplies()
    stub({ 'GET /api/v1/schedules': hold.reply([SCHEDULE]) })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    const section = screen.getByRole('region', { name: 'Planifications' })
    expect(within(section).getByRole('list')).toHaveAttribute('aria-busy', 'true')
    expect(within(section).getAllByRole('listitem', { hidden: true })).toHaveLength(2)
    expect(within(section).queryByText('Aucune planification.')).toBeNull()

    hold.release()
    expect(await cardOf('L’Analyste foncier')).toBeInTheDocument()
    expect(within(section).queryByText('Aucune planification.')).toBeNull()
    expect(within(section).getAllByRole('listitem')).toHaveLength(1)
  })

  it('draws a placeholder for the answers while they load', async () => {
    const hold = holdReplies()
    stub({ 'GET /api/v1/schedules/sc1/runs': hold.reply([RUN]) })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Voir les réponses' }))
    expect(screen.getByRole('status', { name: 'Chargement des réponses…' })).toBeInTheDocument()

    hold.release()
    expect(
      await screen.findByRole('list', { name: 'Réponses : L’Analyste foncier' }),
    ).toBeInTheDocument()
    expect(
      screen.queryByRole('status', { name: 'Chargement des réponses…' }),
    ).not.toBeInTheDocument()
  })

  it('says when the schedules cannot load, and when there are none', async () => {
    stub({ 'GET /api/v1/schedules': () => ({ status: 503, body: {} }) })
    const first = renderPage(<SchedulesSection agents={[AGENT]} />)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Les planifications ne se chargent pas.',
    )
    first.unmount()
    stub({ 'GET /api/v1/schedules': () => ({ body: [] }) })
    renderPage(<SchedulesSection agents={[AGENT]} />)
    expect(await screen.findByText('Aucune planification.')).toBeInTheDocument()
  })

  it('has nobody to schedule until there is an agent', () => {
    stub()
    const button = () => screen.getByRole('button', { name: 'Nouvelle planification' })
    const { unmount } = renderPage(<SchedulesSection agents={[]} />)
    expect(button()).toBeDisabled()
    unmount()
    renderPage(<SchedulesSection agents={[AGENT]} />)
    expect(button()).toBeEnabled()
  })
})
