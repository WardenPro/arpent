import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from './App'
import { holdReplies, ME, sent, stubApi } from './test/utils'

const MAIN = 'Navigation principale'

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('App', () => {
  it('routes the home and pricing pages', async () => {
    stubApi()
    renderAt('/')
    expect(await screen.findByRole('heading', { name: 'Bonjour Camille' })).toBeInTheDocument()
  })

  it('shows Tarifs with the month', async () => {
    stubApi()
    renderAt('/tarifs')
    expect(await screen.findByRole('heading', { name: 'Tarifs' })).toBeInTheDocument()
    expect(await screen.findByText('10 %', { selector: 'p' })).toBeInTheDocument()
  })

  it('shows the app as placeholders while the session is checked, then the page', async () => {
    const hold = holdReplies()
    stubApi({ 'GET /api/v1/me': hold.reply(ME) })
    renderAt('/')
    expect(screen.getByRole('status', { name: 'Chargement de l’application…' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    hold.release()
    expect(await screen.findByRole('heading', { name: 'Bonjour Camille' })).toBeInTheDocument()
    expect(
      screen.queryByRole('status', { name: 'Chargement de l’application…' }),
    ).not.toBeInTheDocument()
  })

  it('opens the admin page to admins only', async () => {
    stubApi()
    renderAt('/admin')
    expect(await screen.findByRole('heading', { name: 'Page introuvable' })).toBeInTheDocument()
  })

  it('has a 404 page', async () => {
    stubApi()
    renderAt('/nope')
    expect(await screen.findByRole('heading', { name: 'Page introuvable' })).toBeInTheDocument()
  })

  it('collapses and expands the sidebar', async () => {
    stubApi()
    renderAt('/')
    await userEvent.click(await screen.findByRole('button', { name: 'Déplier la barre latérale' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Replier la barre latérale' }))
    expect(screen.queryByRole('complementary', { name: MAIN })).not.toBeInTheDocument()
    // Folded, the rail keeps its destinations as icons.
    const rail = screen.getByRole('complementary', { name: 'Raccourcis' })
    expect(within(rail).getByRole('link', { name: 'Documents' })).toHaveAttribute(
      'href',
      '/documents',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Déplier la barre latérale' }))
    expect(screen.getByRole('complementary', { name: MAIN })).toBeInTheDocument()
  })

  describe('on a phone', () => {
    afterEach(() => vi.unstubAllGlobals())
    const phone = () =>
      vi.stubGlobal('matchMedia', (query: string) => ({
        matches: query === '(max-width: 767px)',
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
      }))

    it('starts folded and folds again once a link of the drawer is followed', async () => {
      phone()
      stubApi()
      renderAt('/')
      await userEvent.click(
        await screen.findByRole('button', { name: 'Déplier la barre latérale' }),
      )
      await userEvent.click(screen.getByRole('link', { name: 'Documents' }))
      expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
      expect(screen.queryByRole('complementary', { name: MAIN })).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Déplier la barre latérale' })).toBeInTheDocument()
    })

    it('starts folded on any page, not just the home page', async () => {
      phone()
      stubApi()
      renderAt('/documents')
      expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
      expect(screen.queryByRole('complementary', { name: MAIN })).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Déplier la barre latérale' })).toBeInTheDocument()
    })
  })

  it('keeps the rail open on a wide screen when one of its links is followed', async () => {
    stubApi()
    renderAt('/')
    await userEvent.click(await screen.findByRole('button', { name: 'Déplier la barre latérale' }))
    await userEvent.click(await screen.findByRole('link', { name: 'Documents' }))
    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
    expect(screen.getByRole('complementary', { name: MAIN })).toBeInTheDocument()
  })

  it('asks a signed-out visitor to log in, then shows the page they opened', async () => {
    let signedIn = false
    const spy = stubApi({
      'GET /api/v1/me': () =>
        signedIn ? { body: ME } : { status: 401, body: { detail: 'connexion requise' } },
      'POST /api/v1/auth/login': async (_u, req) => {
        const body = (await req.json()) as { password: string }
        if (body.password !== 'correct horse battery')
          return { status: 401, body: { detail: 'e-mail ou mot de passe incorrect' } }
        signedIn = true
        return { body: ME }
      },
    })
    renderAt('/documents')
    expect(await screen.findByRole('heading', { name: 'Connexion' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('E-mail'), 'moi@exemple.fr')
    await userEvent.type(screen.getByLabelText('Mot de passe'), 'wrong')
    await userEvent.click(screen.getByRole('button', { name: 'Se connecter' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('E-mail ou mot de passe incorrect')
    await userEvent.clear(screen.getByLabelText('Mot de passe'))
    await userEvent.type(screen.getByLabelText('Mot de passe'), 'correct horse battery')
    await userEvent.click(screen.getByRole('button', { name: 'Se connecter' }))
    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Mon compte (Camille)' })).toHaveAttribute(
      'href',
      '/compte',
    )
    expect(sent(spy).filter((r) => r === 'POST /api/v1/auth/login')).toHaveLength(2)
  })

  it('says so when the server is down', async () => {
    let up = false
    stubApi({ 'GET /api/v1/me': () => (up ? { body: ME } : { status: 502, body: {} }) })
    renderAt('/')
    expect(await screen.findByText('Le serveur ne répond pas.')).toBeInTheDocument()
    up = true
    await userEvent.click(screen.getByRole('button', { name: 'Réessayer' }))
    await waitFor(() => expect(screen.getByRole('navigation')).toBeInTheDocument())
  })

  it('registers from an invite link, reserved address included', async () => {
    const spy = stubApi({
      'GET /api/v1/me': () => ({ status: 401, body: { detail: 'connexion requise' } }),
      'GET /api/v1/auth/invite/tok': () => ({ body: { email: 'ami@exemple.fr', expires_at: 1 } }),
      'POST /api/v1/auth/register': async (_u, req) => {
        expect(await req.json()).toEqual({
          token: 'tok',
          email: 'ami@exemple.fr',
          name: 'Ami',
          password: 'long enough pw',
        })
        return { body: { ...ME, email: 'ami@exemple.fr', name: 'Ami' } }
      },
      'GET /api/v1/listings': () => ({ body: { total: 0, page: 1, page_size: 20, listings: [] } }),
    })
    renderAt('/invitation/tok')
    expect(await screen.findByRole('heading', { name: 'Créer votre compte' })).toBeInTheDocument()
    expect(screen.getByLabelText('E-mail')).toHaveValue('ami@exemple.fr')
    expect(screen.getByLabelText('E-mail')).toHaveAttribute('readonly')
    await userEvent.type(screen.getByLabelText('Prénom ou pseudo'), 'Ami')
    await userEvent.type(screen.getByLabelText(/Mot de passe/), 'long enough pw')
    await userEvent.click(screen.getByRole('button', { name: 'Créer mon compte' }))
    expect(
      await screen.findByRole('heading', { name: 'Explorer les annonces' }),
    ).toBeInTheDocument()
    expect(sent(spy)).toContain('POST /api/v1/auth/register')
  })

  it('explains a dead invite link', async () => {
    stubApi({
      'GET /api/v1/me': () => ({ status: 401, body: {} }),
      'GET /api/v1/auth/invite/old': () => ({
        status: 404,
        body: { detail: 'invitation invalide ou expirée' },
      }),
    })
    renderAt('/invitation/old')
    expect(await screen.findByRole('heading', { name: 'Invitation invalide' })).toBeInTheDocument()
  })

  it('lets an open invite take any address and shows refusals', async () => {
    stubApi({
      'GET /api/v1/me': () => ({ status: 401, body: {} }),
      'GET /api/v1/auth/invite/open': () => ({ body: { email: null, expires_at: 1 } }),
      'POST /api/v1/auth/register': () => ({
        status: 409,
        body: { detail: 'un compte existe déjà pour cette adresse' },
      }),
    })
    renderAt('/invitation/open')
    const email = await screen.findByLabelText('E-mail')
    expect(email).not.toHaveAttribute('readonly')
    await userEvent.type(email, 'deja@exemple.fr')
    await userEvent.type(screen.getByLabelText(/Mot de passe/), 'long enough pw')
    await userEvent.click(screen.getByRole('button', { name: 'Créer mon compte' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Un compte existe déjà pour cette adresse',
    )
  })
})
