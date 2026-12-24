import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { holdReplies, ME, MONTH, freeMonth, renderPage, sent, stubApi } from '../test/utils'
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
  stage: 'to_review' as const,
  note: '',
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
    for (const title of ['Chats récents', 'Favoris', 'Recherches', 'Vues récemment']) {
      expect(screen.getByRole('button', { name: title })).toBeInTheDocument()
    }
    expect(screen.getByRole('link', { name: 'Notifications' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Tarifs' })).toBeInTheDocument()
    // The agents live on their own page (Explorer › Agents), not twice in the rail.
    expect(screen.queryByRole('button', { name: 'Vos agents' })).not.toBeInTheDocument()
    expect(await screen.findByText('Aucun favori.')).toBeInTheDocument()
    expect(screen.getByText('Aucune recherche sauvegardée.')).toBeInTheDocument()
  })

  it('counts unread notifications next to the entry', async () => {
    stubApi({ 'GET /api/v1/notifications': () => ({ body: { unread: 3, items: [] } }) })
    renderSidebar()
    const link = screen.getByRole('link', { name: /^Notifications/ })
    await waitFor(() => expect(link).toHaveTextContent('Notifications3 non lues'))
  })

  it('marks the conversation on screen', async () => {
    const chat = { created_at: 1, updated_at: 1, pending: false }
    stubApi({
      'GET /api/v1/chats': () => ({
        body: [
          { ...chat, id: 'a', title: 'Ouverte' },
          { ...chat, id: 'b', title: 'Une autre' },
        ],
      }),
    })
    renderSidebar({}, '/chat/a')
    expect(await screen.findByRole('link', { name: 'Ouverte' })).toHaveClass('bg-panel-hover')
    expect(screen.getByRole('link', { name: 'Une autre' })).not.toHaveClass('bg-panel-hover')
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

  it.each([
    ['the questions asked', { questions: 12, percent: 40 }, 'Questions du mois', '12 sur 30', '40'],
    ['a rounded share', { questions: 1, percent: 3.3 }, 'Questions du mois', '1 sur 30', '3'],
    [
      'no more than was given',
      { questions: 31, percent: 103 },
      'Questions du mois',
      '30 sur 30',
      '100',
    ],
    ['the cost when it runs ahead', { questions: 12, percent: 72.4 }, 'Votre mois', '72 %', '72'],
    [
      'the cost of who has no limit',
      { limit_questions: 0, percent: 10 },
      'Votre mois',
      '10 %',
      '10',
    ],
  ])('gauges %s', async (_, month, label, value, now) => {
    stubApi({ 'GET /api/v1/me/month': () => ({ body: { ...MONTH, ...month } }) })
    renderSidebar()
    const bar = await screen.findByRole('progressbar', { name: 'Quota mensuel utilisé' })
    expect(bar).toHaveAttribute('aria-valuenow', now)
    expect(bar.parentElement).toHaveTextContent(`${label}${value}`)
  })

  it('gauges the questions a free account was given', async () => {
    stubApi({ 'GET /api/v1/me/month': () => ({ body: freeMonth(1) }) })
    renderSidebar()
    const bar = await screen.findByRole('progressbar', { name: 'Questions offertes utilisées' })
    expect(bar).toHaveAttribute('aria-valuenow', '33')
    expect(bar.parentElement).toHaveTextContent('Questions offertes1 sur 3')
  })

  it('draws no gauge when the month does not load', async () => {
    stubApi({ 'GET /api/v1/me/month': () => ({ status: 500, body: {} }) })
    renderSidebar()
    await waitFor(() =>
      expect(screen.queryByRole('status', { name: 'Chargement de votre mois…' })).toBeNull(),
    )
    expect(screen.queryByRole('progressbar')).toBeNull()
  })

  it('folds when the backdrop beside the open drawer is tapped (phone)', async () => {
    stubApi()
    const { onToggle } = renderSidebar()
    await userEvent.click(screen.getByRole('button', { name: 'Fermer le menu' }))
    expect(onToggle).toHaveBeenCalledOnce()
  })

  it('draws a folded rail of icons', async () => {
    stubApi({ 'GET /api/v1/notifications': () => ({ body: { items: [], unread: 3 } }) })
    const { onToggle } = renderSidebar({ collapsed: true })
    expect(
      screen.queryByRole('complementary', { name: 'Navigation principale' }),
    ).not.toBeInTheDocument()
    const rail = screen.getByRole('navigation', { name: 'Navigation' })
    const links = within(rail).getAllByRole('link')
    expect(links.map((a) => a.getAttribute('href'))).toEqual([
      '/',
      '/chat',
      '/documents',
      '/annonces',
      '/carte',
      '/agents',
      '/favoris',
      '/notifications',
    ])
    // The current page stands out in the accent colour; the others stay muted.
    expect(links[0]).toHaveAttribute('aria-current', 'page')
    expect(links[0]).toHaveClass('bg-accent/10', 'text-accent-fg')
    expect(links[4]).not.toHaveClass('text-accent-fg')
    expect(links[4]).toHaveClass('text-muted')
    // Each icon is named, for a screen reader and as a tooltip.
    expect(within(rail).getByRole('link', { name: 'Carte' })).toHaveAttribute('title', 'Carte')
    expect(
      await within(rail).findByRole('link', { name: 'Notifications, 3 non lues' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Tarifs' })).toHaveAttribute('href', '/tarifs')
    expect(screen.getByRole('link', { name: /Mon compte/ })).toHaveAttribute('href', '/compte')
    expect(within(rail).getByRole('link', { name: 'Favoris' })).toHaveAttribute('href', '/favoris')
    // The searches have no page of their own: their icon unfolds the rail.
    await userEvent.click(within(rail).getByRole('button', { name: 'Recherches sauvegardées' }))
    await userEvent.click(screen.getByRole('button', { name: 'Déplier la barre latérale' }))
    expect(onToggle).toHaveBeenCalledTimes(2)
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
    // The page of every favourite, from the open rail too: a phone has only that one.
    expect(screen.getByRole('link', { name: 'Tout voir : favoris' })).toHaveAttribute(
      'href',
      '/favoris',
    )
    expect(screen.getByRole('link', { name: 'Vue mer' })).toHaveAttribute(
      'href',
      '/annonces?q=vue+mer',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Effacer' }))
    expect(await screen.findByText('Aucune annonce consultée.')).toBeInTheDocument()
    expect(sent(spy)).toContain('DELETE /api/v1/me/recent')
  })

  it('shows a favourite at its price today, and how it moved since it was kept', async () => {
    stubApi({
      'GET /api/v1/me/favorites': () => ({
        body: [
          { ...SAVED, id: 'a', title: 'Baissé', price: 1400, price_now: 1330 },
          { ...SAVED, id: 'b', title: 'Monté', price: 1400, price_now: 1470 },
          { ...SAVED, id: 'c', title: 'Inconnu', price: 1400, price_now: null },
        ],
      }),
    })
    renderSidebar()
    const down = await screen.findByRole('link', { name: /Baissé/ })
    expect(down).toHaveTextContent(/1\s330 € \/mois−5 % depuis l’ajout/)
    expect(within(down).getByText(/−5 %/)).toHaveClass('text-success-fg')
    const up = screen.getByRole('link', { name: /Monté/ })
    expect(within(up).getByText(/\+5 %/)).toHaveClass('text-accent-fg')
    expect(screen.getByRole('link', { name: /Inconnu/ })).toHaveTextContent(
      /^1\s400 € \/moisInconnu$/,
    )
  })

  it('shows three rows of each list, then « Voir plus » unrolls the rest', async () => {
    const listings = ['a', 'b', 'c', 'd', 'e'].map((id) => ({ ...SAVED, id, title: `Bien ${id}` }))
    stubApi({
      'GET /api/v1/me/favorites': () => ({ body: listings }),
      'GET /api/v1/me/recent': () => ({ body: listings.slice(0, 3) }),
      'GET /api/v1/me/searches': () => ({
        body: ['1', '2', '3', '4'].map((id) => ({
          id,
          name: `Recherche ${id}`,
          query: '',
          created_at: 1,
        })),
      }),
    })
    renderSidebar()
    await screen.findByRole('link', { name: 'Recherche 3' })
    expect(screen.queryByRole('link', { name: 'Recherche 4' })).not.toBeInTheDocument()
    // Favourites show a, b, c; the recent views show the same three, and need no toggle.
    expect(screen.getAllByRole('link', { name: /Bien c/ })).toHaveLength(2)
    expect(screen.queryByRole('link', { name: /Bien d/ })).not.toBeInTheDocument()
    const toggles = screen.getAllByRole('button', { name: 'Voir plus' })
    expect(toggles).toHaveLength(2)

    await userEvent.click(toggles[0] as HTMLElement)
    expect(screen.getByRole('link', { name: /Bien e/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Voir moins' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Voir plus' }))
    expect(screen.getByRole('link', { name: 'Recherche 4' })).toBeInTheDocument()
  })

  it('draws placeholder rows, not the empty hints, while the lists load', async () => {
    const hold = holdReplies()
    stubApi({
      'GET /api/v1/chats': hold.reply([]),
      'GET /api/v1/me/favorites': hold.reply([SAVED]),
      'GET /api/v1/me/recent': hold.reply([]),
      'GET /api/v1/me/searches': hold.reply([]),
      'GET /api/v1/me/month': hold.reply(MONTH),
    })
    renderSidebar()
    for (const name of [
      'Chargement : chats récents',
      'Chargement : favoris',
      'Chargement : recherches',
      'Chargement : vues récemment',
      'Chargement de votre mois…',
    ]) {
      expect(screen.getByRole('status', { name })).toHaveAttribute('aria-busy', 'true')
    }
    expect(screen.queryByText(/^Aucun|^Vos conversations/)).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByRole('link', { name: /T3 vue mer/ })).toBeInTheDocument()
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
          body: { token: 't', url: 'https://arpent.example/invitation/t', expires_at: 1 },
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
      'https://arpent.example/invitation/t',
    )
    const writeText = vi.fn(() => Promise.resolve())
    Object.assign(navigator, { clipboard: { writeText } })
    await userEvent.click(screen.getByRole('button', { name: 'Copier le lien' }))
    expect(writeText).toHaveBeenCalledWith('https://arpent.example/invitation/t')
    expect(await screen.findByText('Lien copié.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Fermer' }))
    expect(sent(spy)).toContain('POST /api/v1/admin/invites')
  })
})
