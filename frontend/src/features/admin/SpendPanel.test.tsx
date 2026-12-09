import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { holdReplies, renderPage, sent, stubApi } from '../../test/utils'
import { SpendPanel } from './SpendPanel'

const LINE = {
  calls: 4,
  input_tokens: 1_000,
  cache_read_tokens: 600,
  cache_write_tokens: 200,
  output_tokens: 100,
  cache_rate: 0.6,
  cost_usd: 0.0123,
}
const CHASSEUR = { ...LINE, label: "Le Chasseur d'affaires" }

afterEach(() => vi.restoreAllMocks())

describe('SpendPanel', () => {
  it('shows the cache rate and the cost per agent and per run, for the period chosen', async () => {
    const spy = stubApi({
      'GET /api/v1/admin/usage': (url) =>
        url.searchParams.get('days') === '7'
          ? {
              body: {
                days: 7,
                total: { ...LINE, label: 'Total', cost_usd: 0.5 },
                agents: [],
                runs: [],
              },
            }
          : {
              body: {
                days: 30,
                total: { ...LINE, label: 'Total' },
                agents: [
                  CHASSEUR,
                  { ...LINE, label: 'Sans agent', calls: 1, cache_rate: 0, cost_usd: 0.002 },
                ],
                runs: [{ ...CHASSEUR, id: 'r1', status: 'done', created_at: 1_786_000_000 }],
              },
            },
    })
    renderPage(<SpendPanel />)

    expect(await screen.findByText(/relus du cache/)).toHaveTextContent('60')
    const agents = screen.getByRole('table', { name: /par agent/ })
    const row = within(agents).getByRole('rowheader', { name: "Le Chasseur d'affaires" })
    expect(row.closest('tr')).toHaveTextContent('0,0123')
    const runs = screen.getByRole('table', { name: /par run/ })
    expect(within(runs).getByRole('cell', { name: 'terminé' })).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText('Période'), '7')
    expect(await screen.findByText(/0,50/)).toBeInTheDocument()
    expect(sent(spy)).toContain('GET /api/v1/admin/usage?days=7')
  })

  it('says so when nothing was spent in the period', async () => {
    stubApi({
      'GET /api/v1/admin/usage': () => ({
        body: { days: 30, total: { ...LINE, label: 'Total', calls: 0 }, agents: [], runs: [] },
      }),
    })
    renderPage(<SpendPanel />)
    expect(await screen.findByText('Aucun appel sur la période.')).toBeInTheDocument()
  })

  it('draws placeholders while the period is costed, the period still at hand', async () => {
    const hold = holdReplies()
    stubApi({
      'GET /api/v1/admin/usage': hold.reply({
        days: 30,
        total: { ...LINE, label: 'Total', calls: 0 },
        agents: [],
        runs: [],
      }),
    })
    renderPage(<SpendPanel />)
    expect(screen.getByRole('status', { name: 'Calcul du coût…' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    expect(screen.getByLabelText('Période')).toBeInTheDocument()

    hold.release()
    expect(await screen.findByText('Aucun appel sur la période.')).toBeInTheDocument()
    expect(screen.queryByRole('status', { name: 'Calcul du coût…' })).not.toBeInTheDocument()
  })

  it('says when the figures cannot be read', async () => {
    stubApi({ 'GET /api/v1/admin/usage': () => ({ status: 500, body: { detail: 'erreur' } }) })
    renderPage(<SpendPanel />)
    expect(await screen.findByText('Coût indisponible.')).toBeInTheDocument()
  })
})
