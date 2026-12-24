import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import type { AdminUser } from '../../api/client'
import { freeMonth, holdReplies, ME, MONTH, renderPage, sent, stubApi } from '../../test/utils'
import { AdminPage } from './AdminPage'

const ADMIN = { ...ME, is_admin: true }
const user = (id: string, extra: Partial<AdminUser> = {}): AdminUser => ({
  id,
  email: `${id}@exemple.fr`,
  name: id,
  is_admin: false,
  disabled: false,
  created_at: 1,
  subscribed: false,
  quota_usd: null,
  quota_tokens: null,
  quota_questions: null,
  month: MONTH,
  ...extra,
})
const STATUS = {
  providers: [
    {
      name: 'local',
      type: 'fake',
      models: ['local/rapide'],
      labels: ['Rapide'],
      vision: [false],
      key_set: true,
    },
  ],
  problems: ['anthropic : variable ANTHROPIC_API_KEY absente, fournisseur ignoré'],
  default_model: 'local/rapide',
  release: 'v0.1.90',
  mcp: { ok: true, tools: 28 },
  databases: { listings_db: true, dvf_db: false, frontend: true },
  brightdata_today_usd: 0.42,
  brightdata_max_usd: 5,
}

afterEach(() => vi.restoreAllMocks())

const patched: unknown[] = []

function stubAdmin(extra = {}) {
  patched.length = 0
  let users = [user('u1', { name: 'Camille', is_admin: true }), user('bob')]
  return stubApi({
    'GET /api/v1/admin/users': () => ({ body: users }),
    'PATCH /api/v1/admin/users/*': async (url, req) => {
      const id = url.pathname.split('/').pop()
      const body = (await req.json()) as Partial<AdminUser>
      patched.push(body)
      users = users.map((u) => (u.id === id ? { ...u, ...body } : u))
      return { body: users.find((u) => u.id === id) }
    },
    'DELETE /api/v1/admin/users/*': (url) => {
      users = users.filter((u) => u.id !== url.pathname.split('/').pop())
      return { status: 204 }
    },
    'GET /api/v1/admin/invites': () => ({
      body: [{ id: 'f'.repeat(64), email: null, created_at: 1, expires_at: 1_765_000_000 }],
    }),
    'DELETE /api/v1/admin/invites/*': () => ({ status: 204 }),
    'GET /api/v1/admin/status': () => ({ body: STATUS }),
    'POST /api/v1/admin/providers/test': () => ({ body: { ok: true, duration_ms: 87 } }),
    'GET /api/v1/admin/usage': () => ({
      body: {
        days: 30,
        total: {
          label: 'Total',
          calls: 0,
          input_tokens: 0,
          cache_read_tokens: 0,
          cache_write_tokens: 0,
          output_tokens: 0,
          cache_rate: 0,
          cost_usd: 0,
        },
        agents: [],
        runs: [],
      },
    }),
    ...extra,
  })
}

describe('AdminPage', () => {
  it('edits, quotas and deletes accounts, never locking the admin out', async () => {
    const spy = stubAdmin()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText('bob@exemple.fr')).toBeInTheDocument()
    expect(screen.getByLabelText('Désactivé : u1@exemple.fr')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Supprimer u1@exemple.fr' })).toBeNull()
    await userEvent.click(screen.getByLabelText('Désactivé : bob@exemple.fr'))
    await waitFor(() => expect(screen.getByLabelText('Désactivé : bob@exemple.fr')).toBeChecked())

    const bob = screen.getByRole('row', { name: /bob@exemple\.fr/ })
    await userEvent.click(within(bob).getByRole('button', { name: 'Quota' }))
    const dialog = await screen.findByRole('dialog', { name: 'Quota de bob' })
    await userEvent.type(within(dialog).getByLabelText(/Coût estimé/), 'abc')
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Un nombre positif')
    await userEvent.clear(within(dialog).getByLabelText(/Coût estimé/))
    await userEvent.type(within(dialog).getByLabelText(/Coût estimé/), '12,5')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    await userEvent.click(screen.getByRole('button', { name: 'Supprimer bob@exemple.fr' }))
    await waitFor(() => expect(screen.queryByText('bob@exemple.fr')).toBeNull())
    expect(sent(spy)).toEqual(
      expect.arrayContaining(['PATCH /api/v1/admin/users/bob', 'DELETE /api/v1/admin/users/bob']),
    )
    expect(patched[1]).toEqual({ quota_questions: null, quota_usd: 12.5, quota_tokens: null })
  })

  it('opens and closes a subscription; an admin has it all already', async () => {
    stubAdmin()
    patched.length = 0
    renderPage(<AdminPage me={ADMIN} />)
    const bob = await screen.findByLabelText('Abonné : bob@exemple.fr')
    expect(bob).not.toBeChecked()
    expect(screen.getByLabelText('Abonné : u1@exemple.fr')).toBeChecked()
    expect(screen.getByLabelText('Abonné : u1@exemple.fr')).toBeDisabled()
    await userEvent.click(bob)
    await waitFor(() => expect(bob).toBeChecked())
    await waitFor(() => expect(bob).toBeEnabled())
    await userEvent.click(bob)
    await waitFor(() => expect(bob).not.toBeChecked())
    expect(patched).toEqual([{ subscribed: true }, { subscribed: false }])
  })

  it('leaves the other boxes of another admin alone', async () => {
    stubAdmin({
      'GET /api/v1/admin/users': () => ({ body: [user('u1'), user('zoe', { is_admin: true })] }),
    })
    renderPage(<AdminPage me={ADMIN} />)
    const subscribed = await screen.findByLabelText('Abonné : zoe@exemple.fr')
    expect(subscribed).toBeChecked()
    expect(subscribed).toBeDisabled()
    expect(screen.getByLabelText('Administrateur : zoe@exemple.fr')).toBeEnabled()
    expect(screen.getByLabelText('Désactivé : zoe@exemple.fr')).toBeEnabled()
    expect(screen.getByLabelText('Désactivé : zoe@exemple.fr')).not.toBeChecked()
  })

  it('sets a number of questions; in grey, the site’s own limits where nobody set one', async () => {
    stubAdmin({
      'GET /api/v1/admin/users': () => ({
        body: [
          user('u1', { is_admin: true }),
          user('bob', { quota_usd: 9, month: { ...MONTH, limit_usd: 9 } }),
          user('eve', { month: freeMonth(1), quota_questions: 3, quota_tokens: 7 }),
          user('new', { month: null }),
        ],
      }),
    })
    patched.length = 0
    renderPage(<AdminPage me={ADMIN} />)
    const quota = async (name: string) => {
      const row = await screen.findByRole('row', { name: new RegExp(`${name}@exemple`) })
      await userEvent.click(within(row).getByRole('button', { name: 'Quota' }))
      return within(await screen.findByRole('dialog', { name: `Quota de ${name}` }))
    }
    const grey = (d: Awaited<ReturnType<typeof quota>>) =>
      d.getAllByRole('textbox').map((f) => f.getAttribute('placeholder') ?? '')
    let dialog = await quota('new')
    expect(grey(dialog)).toEqual(['', '', ''])
    await userEvent.click(dialog.getByRole('button', { name: 'Fermer' }))
    dialog = await quota('eve')
    expect(grey(dialog)).toEqual(['', '5', ''])
    expect(dialog.getByLabelText('Questions offertes, une seule fois')).toHaveValue('3')
    await userEvent.click(dialog.getByRole('button', { name: 'Fermer' }))
    dialog = await quota('bob')
    expect(grey(dialog)).toEqual(['30', '', '2000000'])
    await userEvent.type(dialog.getByLabelText('Questions par mois'), 'x')
    expect(dialog.getByRole('alert')).toHaveTextContent('Un nombre positif')
    await userEvent.clear(dialog.getByLabelText('Questions par mois'))
    await userEvent.type(dialog.getByLabelText('Questions par mois'), '49,6')
    await userEvent.type(dialog.getByLabelText('Tokens par mois'), '8000000')
    await userEvent.click(dialog.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(patched).toEqual([{ quota_questions: 50, quota_usd: 9, quota_tokens: 8_000_000 }])
  })

  it('makes a reset link for someone else, never for the admin or a disabled account', async () => {
    const spy = stubAdmin({
      'POST /api/v1/admin/users/bob/reset-link': () => ({
        status: 201,
        body: { url: 'https://arpent.example/reinitialiser/xyz', expires_at: 1 },
      }),
    })
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText('bob@exemple.fr')).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Lien de réinitialisation pour u1@exemple.fr' }),
    ).toBeNull()
    await userEvent.click(
      screen.getByRole('button', { name: 'Lien de réinitialisation pour bob@exemple.fr' }),
    )
    const dialog = await screen.findByRole('dialog', { name: 'Réinitialiser le mot de passe' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Créer le lien' }))
    expect(await within(dialog).findByLabelText('Lien de réinitialisation')).toHaveValue(
      'https://arpent.example/reinitialiser/xyz',
    )
    expect(sent(spy)).toContain('POST /api/v1/admin/users/bob/reset-link')
  })

  it('lists pending invites and shows the service status', async () => {
    const spy = stubAdmin()
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText('Lien ouvert')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Révoquer' }))
    await waitFor(() =>
      expect(sent(spy)).toContain(`DELETE /api/v1/admin/invites/${'f'.repeat(64)}`),
    )

    expect(await screen.findByText(/Serveur MCP \(28 outils\)/)).toBeInTheDocument()
    expect(screen.getByText('Arpent v0.1.90')).toBeInTheDocument()
    expect(screen.getByText('Ventes DVF')).toHaveTextContent('Ventes DVF')
    expect(screen.getAllByText(/en panne/)).toHaveLength(2) // DVF, and the config problem
    expect(screen.getByText(/ANTHROPIC_API_KEY absente/)).toBeInTheDocument()
    expect(screen.getByText(/BrightData aujourd’hui/)).toHaveTextContent('0,42')
    await userEvent.click(screen.getByRole('button', { name: 'Tester la connexion' }))
    expect(await screen.findByRole('status')).toHaveTextContent('répond (87 ms)')
  })

  it('draws placeholder rows for the accounts and the invites while they load', async () => {
    const hold = holdReplies()
    stubAdmin({
      'GET /api/v1/admin/users': hold.reply([
        user('u1', { name: 'Camille', is_admin: true }),
        user('bob'),
      ]),
      'GET /api/v1/admin/invites': hold.reply([
        { id: 'f'.repeat(64), email: null, created_at: 1, expires_at: 1_765_000_000 },
      ]),
    })
    renderPage(<AdminPage me={ADMIN} />)
    const table = screen.getByRole('table')
    expect(table.querySelector('tbody')).toHaveAttribute('aria-busy', 'true')
    const [header, ...rows] = within(table).getAllByRole('row', { hidden: true })
    expect(rows).toHaveLength(3)
    // A bar under every heading, so nothing moves when the accounts arrive.
    for (const row of rows) expect(row.children).toHaveLength(header!.children.length)
    expect(screen.queryByText('Aucune invitation en attente.')).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByText('bob@exemple.fr')).toBeInTheDocument()
    expect(await screen.findByText('Lien ouvert')).toBeInTheDocument()
    expect(within(table).getAllByRole('row', { hidden: true })).toHaveLength(3)
  })

  it('draws the service status as placeholders while it is checked', async () => {
    const hold = holdReplies()
    stubAdmin({ 'GET /api/v1/admin/status': hold.reply(STATUS) })
    renderPage(<AdminPage me={ADMIN} />)
    expect(screen.getByRole('status', { name: 'Vérification du service…' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    expect(screen.queryByText(/Serveur MCP/)).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByText(/Serveur MCP \(28 outils\)/)).toBeInTheDocument()
    expect(
      screen.queryByRole('status', { name: 'Vérification du service…' }),
    ).not.toBeInTheDocument()
  })

  it('says when the status does not load or a model fails', async () => {
    stubAdmin({
      'GET /api/v1/admin/status': () => ({
        body: { ...STATUS, release: null, mcp: { ok: false, tools: 0 } },
      }),
      'POST /api/v1/admin/providers/test': () => ({
        body: { ok: false, duration_ms: 3, error: 'le fournisseur a répondu 401' },
      }),
    })
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText(/Serveur MCP injoignable/)).toBeInTheDocument()
    expect(screen.getByText('Version non renseignée')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Tester la connexion' }))
    expect(await screen.findByRole('status')).toHaveTextContent(
      'échec : le fournisseur a répondu 401',
    )
  })

  // At noon: a minute before midnight is another day, and the page then says which.
  const NOON = new Date(2026, 11, 9, 12)
  const WATCH = {
    last_pass_at: NOON.getTime() / 1000 - 60,
    favorites: 1,
    areas: 4,
    spent_usd: 0.0225,
    ceiling_usd: 0.1,
    stopped: null,
    paused_until: null,
  }
  const withWatch = (price_watch: unknown) => {
    vi.useFakeTimers({ toFake: ['Date'], now: NOON })
    onTestFinished(() => void vi.useRealTimers())
    stubAdmin({ 'GET /api/v1/admin/status': () => ({ body: { ...STATUS, price_watch } }) })
  }

  it('says what the price readings did today and spent', async () => {
    withWatch(WATCH)
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText(/^Relus aujourd’hui/)).toHaveTextContent(
      /1 favori et 4 zones de recherche — 0,0225.\$US sur 0,10.\$US$/,
    )
    expect(screen.getByText('Dernière passe : 11:59')).toBeInTheDocument()
    expect(screen.queryByText(/Coupée|Arrêtée|À l’arrêt|En pause/)).not.toBeInTheDocument()
  })

  it('counts several favourites and a single area', async () => {
    withWatch({ ...WATCH, favorites: 2, areas: 1 })
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText(/^Relus aujourd’hui/)).toHaveTextContent(
      /: 2 favoris et 1 zone de recherche —/,
    )
  })

  it.each([
    ['off', /^Coupée : son plafond est à 0/],
    ['invalid', /ARPENT_PRICE_WATCH_USD_PER_DAY/],
    ['unconfigured', /BrightData n’est pas configuré/],
    ['unreachable', /serveur MCP injoignable/],
    ['ceiling', /son plafond est atteint/],
    ['global_ceiling', /le plafond BrightData du site est atteint/],
    ['blocked', /^En pause : trois pages refusées/],
  ])('says why the price readings stopped: %s', async (stopped, why) => {
    withWatch({ ...WATCH, stopped })
    renderPage(<AdminPage me={ADMIN} />)
    // Set apart from the figures: it is what the admin has to act on.
    expect(await screen.findByText(why)).toHaveClass('text-accent-fg')
  })

  it('says until when they are paused, and when no worker ever ran', async () => {
    withWatch({ ...WATCH, stopped: 'blocked', paused_until: NOON.getTime() / 1000 })
    const { unmount } = renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText(/^En pause jusqu’à 12:00 : trois pages/)).toBeInTheDocument()
    unmount()
    withWatch(null)
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText(/le worker n’a pas encore tourné/)).toBeInTheDocument()
  })

  it('renames a model, then tests it under its new name', async () => {
    const tested: unknown[] = []
    const renamed: unknown[] = []
    const hold = holdReplies()
    const reply = hold.reply({
      ...STATUS,
      providers: [{ ...STATUS.providers[0], models: ['local/rapide-2'] }],
    })
    stubAdmin({
      'PUT /api/v1/admin/providers/model': async (_url: URL, req: Request) => {
        renamed.push(await req.json())
        return reply()
      },
      'POST /api/v1/admin/providers/test': async (_url: URL, req: Request) => {
        tested.push(await req.json())
        return { body: { ok: true, duration_ms: 12 } }
      },
    })
    renderPage(<AdminPage me={ADMIN} />)
    await userEvent.click(
      await screen.findByRole('button', { name: 'Changer le modèle local/rapide' }),
    )
    const field = screen.getByLabelText('Nouveau nom du modèle')
    expect(field).toHaveValue('rapide')
    await userEvent.clear(field)
    await userEvent.type(field, '   ')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await userEvent.type(field, 'rapide-2 ')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByRole('button', { name: 'Enregistrement…' })).toBeDisabled()

    hold.release()
    expect(await screen.findByText('local/rapide-2')).toBeInTheDocument()
    expect(await screen.findByRole('status')).toHaveTextContent('répond (12 ms)')
    expect(renamed).toEqual([{ model: 'local/rapide', name: 'rapide-2' }])
    expect(tested).toEqual([{ model: 'local/rapide-2' }])
  })

  it('changes the name the picker shows, and only sends it when it changed', async () => {
    const sent: unknown[] = []
    stubAdmin({
      'PUT /api/v1/admin/providers/model': async (_url: URL, req: Request) => {
        sent.push(await req.json())
        return {
          body: { ...STATUS, providers: [{ ...STATUS.providers[0], labels: ['Gemma 3'] }] },
        }
      },
    })
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText('Rapide')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Changer le modèle local/rapide' }))
    const shown = screen.getByLabelText('Nom affiché')
    expect(shown).toHaveValue('Rapide')
    expect(shown).toHaveAttribute('maxlength', '40')
    await userEvent.clear(shown)
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await userEvent.type(shown, '  ')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await userEvent.type(shown, 'Gemma 3 ')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Gemma 3')).toBeInTheDocument()
    expect(sent).toEqual([{ model: 'local/rapide', name: 'rapide', label: 'Gemma 3' }])

    await userEvent.click(screen.getByRole('button', { name: 'Changer le modèle local/rapide' }))
    expect(screen.getByLabelText('Nom affiché')).toHaveValue('Gemma 3')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(sent).toHaveLength(2))
    expect(sent[1]).toEqual({ model: 'local/rapide', name: 'rapide' })
  })

  it('marks a model as reading images, and only sends it when it changed', async () => {
    const sent: unknown[] = []
    stubAdmin({
      'PUT /api/v1/admin/providers/model': async (_url: URL, req: Request) => {
        sent.push(await req.json())
        return { body: { ...STATUS, providers: [{ ...STATUS.providers[0], vision: [true] }] } }
      },
    })
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText('Rapide')).toBeInTheDocument()
    expect(screen.queryByText('lit les images')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Changer le modèle local/rapide' }))
    const box = screen.getByRole('checkbox', { name: 'Lit les images' })
    expect(box).not.toBeChecked()
    await userEvent.click(box)
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('lit les images')).toBeInTheDocument()
    expect(sent).toEqual([{ model: 'local/rapide', name: 'rapide', vision: true }])

    await userEvent.click(screen.getByRole('button', { name: 'Changer le modèle local/rapide' }))
    expect(screen.getByRole('checkbox', { name: 'Lit les images' })).toBeChecked()
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(sent).toHaveLength(2))
    expect(sent[1]).toEqual({ model: 'local/rapide', name: 'rapide' })
  })

  it('reads a model the server says nothing about as not reading images', async () => {
    stubAdmin({
      'GET /api/v1/admin/status': () => ({
        body: { ...STATUS, providers: [{ ...STATUS.providers[0], vision: [] }] },
      }),
    })
    renderPage(<AdminPage me={ADMIN} />)
    expect(await screen.findByText('Rapide')).toBeInTheDocument()
    expect(screen.queryByText('lit les images')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Changer le modèle local/rapide' }))
    expect(screen.getByRole('checkbox', { name: 'Lit les images' })).not.toBeChecked()
  })

  it('puts back the image setting on cancel', async () => {
    stubAdmin()
    renderPage(<AdminPage me={ADMIN} />)
    await userEvent.click(
      await screen.findByRole('button', { name: 'Changer le modèle local/rapide' }),
    )
    await userEvent.click(screen.getByRole('checkbox', { name: 'Lit les images' }))
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    await userEvent.click(screen.getByRole('button', { name: 'Changer le modèle local/rapide' }))
    expect(screen.getByRole('checkbox', { name: 'Lit les images' })).not.toBeChecked()
  })

  it('puts back the shown name on cancel', async () => {
    stubAdmin()
    renderPage(<AdminPage me={ADMIN} />)
    await userEvent.click(
      await screen.findByRole('button', { name: 'Changer le modèle local/rapide' }),
    )
    await userEvent.type(screen.getByLabelText('Nom affiché'), ' bis')
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    await userEvent.click(screen.getByRole('button', { name: 'Changer le modèle local/rapide' }))
    expect(screen.getByLabelText('Nom affiché')).toHaveValue('Rapide')
  })

  it('opens the field without the last test result, and drops it on cancel', async () => {
    stubAdmin()
    renderPage(<AdminPage me={ADMIN} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Tester la connexion' }))
    expect(await screen.findByRole('status')).toHaveTextContent('répond (87 ms)')
    await userEvent.click(screen.getByRole('button', { name: 'Changer le modèle local/rapide' }))
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.getByRole('button', { name: 'Tester la connexion' })).toBeInTheDocument()
    expect(screen.queryByText(/répond/)).not.toBeInTheDocument()
  })

  it('keeps the field open and says why when a rename is refused, or drops it', async () => {
    stubAdmin({
      'PUT /api/v1/admin/providers/model': () => ({
        status: 400,
        body: { detail: 'local/x existe déjà' },
      }),
    })
    renderPage(<AdminPage me={ADMIN} />)
    await userEvent.click(
      await screen.findByRole('button', { name: 'Changer le modèle local/rapide' }),
    )
    const field = screen.getByLabelText('Nouveau nom du modèle')
    await userEvent.clear(field)
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await userEvent.type(field, 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('local/x existe déjà')).toHaveAttribute('role', 'alert')

    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByLabelText('Nouveau nom du modèle')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Changer le modèle local/rapide' }))
    expect(screen.getByLabelText('Nouveau nom du modèle')).toHaveValue('rapide')
    expect(screen.queryByText('local/x existe déjà')).not.toBeInTheDocument()
  })
})
