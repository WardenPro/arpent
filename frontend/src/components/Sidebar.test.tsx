import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { holdReplies, makeAgent, ME, MONTH, renderPage, sent, stubApi } from '../test/utils'
import { Sidebar } from './Sidebar'

function renderSidebar(props: Partial<Parameters<typeof Sidebar>[0]> = {}, path = '/') {
  const onToggle = vi.fn()
  const utils = renderPage(<Sidebar me={ME} collapsed={false} onToggle={onToggle} {...props} />, {
    path,
  })
  return { onToggle, ...utils }
}

const SAVED = {
  id: 'a',
  title: 'T3 vue mer',
  price: 1400,
  kind: 'for_rent' as const,
  image: null,
  city: 'La Ciotat',
}

describe('Sidebar', () => {
  it('lists the Explorer entries in the order of the capture', () => {
    stubApi()
    renderSidebar()
    const nav = screen.getByRole('navigation')
    const labels = [...nav.querySelectorAll('a')].map((a) => a.textContent)
    expect(labels).toEqual(['Accueil', 'Documents', 'Annonces', 'Carte', 'Agents'])
  })

  it('shows every block of the reference rail', async () => {
    stubApi()
    renderSidebar()
    for (const title of [
      'Chats récents',
      'Favoris',
      'Recherches',
      'Vues récemment',
      'Vos agents',
    ]) {
      expect(screen.getByRole('button', { name: title })).toBeInTheDocument()
    }
    expect(screen.getByRole('link', { name: 'Notifications' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Tarifs' })).toBeInTheDocument()
    expect(await screen.findByText('Aucun favori.')).toBeInTheDocument()
    expect(screen.getByText('Aucune recherche sauvegardée.')).toBeInTheDocument()
  })

  it('counts unread notifications next to the entry', async () => {
    stubApi({ 'GET /api/v1/notifications': () => ({ body: { unread: 3, items: [] } }) })
    renderSidebar()
    const link = screen.getByRole('link', { name: /^Notifications/ })
    await waitFor(() => expect(link).toHaveTextContent('Notifications3 non lues'))
  })

  it('marks the current page active', () => {
    stubApi()
    renderSidebar({}, '/annonces')
    expect(screen.getByRole('link', { name: 'Annonces' })).toHaveClass('bg-panel-hover')
    expect(screen.getByRole('link', { name: 'Accueil' })).not.toHaveClass('bg-panel-hover')
  })

  it('folds and shows the month gauge', async () => {
    stubApi({ 'GET /api/v1/me/month': () => ({ body: { ...MONTH, percent: 142.4 } }) })
    const { onToggle } = renderSidebar()
    await waitFor(() =>
      expect(screen.getByRole('progressbar', { name: 'Quota mensuel utilisé' })).toHaveAttribute(
        'aria-valuenow',
        '100',
      ),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Replier la barre latérale' }))
    expect(onToggle).toHaveBeenCalledOnce()
  })

  it('folds when the backdrop beside the open drawer is tapped (phone)', async () => {
    stubApi()
    const { onToggle } = renderSidebar()
    await userEvent.click(screen.getByRole('button', { name: 'Fermer le menu' }))
    expect(onToggle).toHaveBeenCalledOnce()
  })

  it('draws a folded rail', async () => {
    stubApi()
    const { onToggle } = renderSidebar({ collapsed: true })
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Déplier la barre latérale' }))
    expect(onToggle).toHaveBeenCalledOnce()
  })

  it('lists the user’s favourites, searches and recent views, and clears the views', async () => {
    let recent = [{ ...SAVED, image: 'https://img.leboncoin.fr/a.jpg' }]
    const spy = stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [SAVED] }),
      'GET /api/v1/me/recent': () => ({ body: recent }),
      'GET /api/v1/me/searches': () => ({
        body: [{ id: 's1', name: 'Vue mer', query: 'q=vue+mer', created_at: 1 }],
      }),
      'DELETE /api/v1/me/recent': () => {
        recent = []
        return { status: 204 }
      },
    })
    renderSidebar()
    await waitFor(() => expect(screen.getAllByRole('link', { name: /T3 vue mer/ })).toHaveLength(2))
    const [fav] = screen.getAllByRole('link', { name: /T3 vue mer/ })
    expect(fav).toHaveAttribute('href', '/annonces/a')
    expect(fav).toHaveTextContent(/1.400 € \/mois/)
    expect(screen.getByRole('link', { name: 'Vue mer' })).toHaveAttribute(
      'href',
      '/annonces?q=vue+mer',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Effacer' }))
    expect(await screen.findByText('Aucune annonce consultée.')).toBeInTheDocument()
    expect(sent(spy)).toContain('DELETE /api/v1/me/recent')
  })

  it('lists the user’s agents first, three of them, each starting a chat', async () => {
    const provided = ['a', 'b', 'c', 'd'].map((id) => makeAgent(id))
    const mine = makeAgent('m', { name: 'Mon agent', system: false })
    stubApi({ 'GET /api/v1/agents': () => ({ body: [...provided, mine] }) })
    renderSidebar()
    const first = await screen.findByRole('link', { name: /Mon agent/ })
    expect(first).toHaveAttribute('href', `/chat?agent=${mine.id}`)
    expect(screen.getByRole('link', { name: /Agent a/ })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Agent c/ })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Voir les 2 autres' })).toHaveAttribute(
      'href',
      '/agents',
    )
  })

  it('draws placeholder rows, not the empty hints, while the lists load', async () => {
    const hold = holdReplies()
    stubApi({
      'GET /api/v1/chats': hold.reply([]),
      'GET /api/v1/me/favorites': hold.reply([SAVED]),
      'GET /api/v1/me/recent': hold.reply([]),
      'GET /api/v1/me/searches': hold.reply([]),
      'GET /api/v1/agents': hold.reply([makeAgent('a')]),
      'GET /api/v1/me/month': hold.reply(MONTH),
    })
    renderSidebar()
    for (const name of [
      'Chargement : chats récents',
      'Chargement : favoris',
      'Chargement : recherches',
      'Chargement : vues récemment',
      'Chargement : vos agents',
      'Chargement de votre mois…',
    ]) {
      expect(screen.getByRole('status', { name })).toHaveAttribute('aria-busy', 'true')
    }
    expect(screen.queryByText(/^Aucun|^Vos conversations/)).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByRole('link', { name: /T3 vue mer/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Agent a/ })).toBeInTheDocument()
    expect(screen.queryByRole('status', { name: /^Chargement/ })).not.toBeInTheDocument()
  })

  it('logs out', async () => {
    const spy = stubApi({ 'POST /api/v1/auth/logout': () => ({ status: 204 }) })
    renderSidebar()
    expect(screen.getByText('moi@exemple.fr')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Inviter un proche' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Se déconnecter' }))
    await waitFor(() => expect(sent(spy)).toContain('POST /api/v1/auth/logout'))
  })

  it('lets the admin create an invite link', async () => {
    const spy = stubApi({
      'POST /api/v1/admin/invites': async (_u, req) => {
        expect(req.headers.get('X-CSRF-Token')).toBe('csrf-1')
        expect(await req.json()).toEqual({ email: 'ami@exemple.fr', days: 7 })
        return {
          status: 201,
          body: { token: 't', url: 'https://lbc.example/invitation/t', expires_at: 1 },
        }
      },
    })
    const { setCsrfToken } = await import('../api/client')
    setCsrfToken('csrf-1')
    renderSidebar({ me: { ...ME, is_admin: true } })
    await userEvent.click(screen.getByRole('button', { name: 'Inviter un proche' }))
    await userEvent.type(screen.getByLabelText(/E-mail/), 'ami@exemple.fr')
    await userEvent.click(screen.getByRole('button', { name: 'Créer le lien' }))
    expect(await screen.findByLabelText('Lien d’invitation')).toHaveValue(
      'https://lbc.example/invitation/t',
    )
    const writeText = vi.fn(() => Promise.resolve())
    Object.assign(navigator, { clipboard: { writeText } })
    await userEvent.click(screen.getByRole('button', { name: 'Copier le lien' }))
    expect(writeText).toHaveBeenCalledWith('https://lbc.example/invitation/t')
    expect(await screen.findByText('Lien copié.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Fermer' }))
    expect(sent(spy)).toContain('POST /api/v1/admin/invites')
  })
})
