import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BrightDataField, BrightDataStatus } from '../../api/client'
import { holdReplies, renderPage, sent, stubApi } from '../../test/utils'
import { BrightDataPanel } from './BrightDataPanel'

const SECRETS = new Set(['token', 'residential_password', 'datacenter_password'])
const KEYS = [
  'token',
  'zone',
  'customer',
  'residential_zone',
  'residential_password',
  'datacenter_zone',
  'datacenter_password',
  'max_usd_per_day',
]

function status(set: Partial<Record<string, Partial<BrightDataField>>>, ready = true) {
  return {
    encryption_ready: ready,
    readable: true,
    fields: KEYS.map((key) => ({
      key,
      secret: SECRETS.has(key),
      set: false,
      source: null,
      hint: null,
      ...set[key],
    })),
    backends: { unlocker: Boolean(set.token), residential: false, datacenter: false },
  } as BrightDataStatus
}

afterEach(() => vi.restoreAllMocks())

describe('BrightDataPanel', () => {
  it('masks saved secrets, locks .env values and sends only what changed', async () => {
    const bodies: unknown[] = []
    const spy = stubApi({
      'GET /api/v1/admin/brightdata': () => ({
        body: status({
          token: { set: true, source: 'site', hint: '…4f2a' },
          zone: { set: true, source: 'env', hint: 'unlocker_fr' },
        }),
      }),
      'PUT /api/v1/admin/brightdata': async (_url, req) => {
        bodies.push(await req.json())
        return { body: status({ token: { set: true, source: 'site', hint: '…9999' } }) }
      },
      'POST /api/v1/admin/brightdata/test': () => ({
        body: { ok: true, duration_ms: 900, detail: 'zone unlocker_fr : sortie en FR' },
      }),
    })
    renderPage(<BrightDataPanel />)
    const token = await screen.findByLabelText('Jeton API')
    expect(token).toHaveAttribute('type', 'password')
    expect(token).toHaveValue('')
    expect(token).toHaveAttribute('placeholder', 'configuré · …4f2a')
    expect(screen.getByLabelText('Zone Web Unlocker')).toBeDisabled()
    expect(screen.getByText('Défini dans .env, prioritaire.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()

    await userEvent.type(screen.getByLabelText('Zone datacenter'), 'dc1')
    await userEvent.click(screen.getByRole('button', { name: 'Effacer : Jeton API' }))
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(bodies).toEqual([{ datacenter_zone: 'dc1', token: '' }]))
    expect(await screen.findByText('Enregistré.')).toBeInTheDocument()

    const [unlocker] = screen.getAllByRole('button', { name: 'Tester' })
    await userEvent.click(unlocker!)
    expect(await screen.findByText(/sortie en FR/)).toBeInTheDocument()
    expect(sent(spy)).toContain('POST /api/v1/admin/brightdata/test')
  })

  it('draws the form as placeholders while the credentials load', async () => {
    const hold = holdReplies()
    stubApi({ 'GET /api/v1/admin/brightdata': hold.reply(status({})) })
    renderPage(<BrightDataPanel />)
    expect(screen.getByRole('status', { name: 'Chargement des identifiants…' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    expect(screen.queryByLabelText('Jeton API')).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByLabelText('Jeton API')).toBeInTheDocument()
    expect(
      screen.queryByRole('status', { name: 'Chargement des identifiants…' }),
    ).not.toBeInTheDocument()
  })

  it('explains how to add the master key when there is none', async () => {
    stubApi({ 'GET /api/v1/admin/brightdata': () => ({ body: status({}, false) }) })
    renderPage(<BrightDataPanel />)
    expect(await screen.findByRole('note')).toHaveTextContent('ARPENT_SECRET_KEY')
    expect(screen.getByLabelText('Jeton API')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })
})
