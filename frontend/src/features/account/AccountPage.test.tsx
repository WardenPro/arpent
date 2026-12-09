import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { SessionOut } from '../../api/client'
import { holdReplies, ME, renderPage, sent, stubApi } from '../../test/utils'
import { AccountPage } from './AccountPage'

const session = (id: string, extra: Partial<SessionOut> = {}): SessionOut => ({
  id: id.padEnd(32, '0'),
  created_at: 1_765_000_000,
  last_seen_at: 1_765_100_000,
  user_agent: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36',
  current: false,
  ...extra,
})

describe('AccountPage', () => {
  it('changes the password, then the list shows the other sessions gone', async () => {
    let sessions = [session('a', { current: true }), session('b', { user_agent: null })]
    let body: unknown
    const spy = stubApi({
      'GET /api/v1/me/sessions': () => ({ body: sessions }),
      'POST /api/v1/me/password': async (_u, req) => {
        body = await req.json()
        sessions = sessions.filter((s) => s.current)
        return { status: 204 }
      },
    })
    renderPage(<AccountPage me={ME} />)
    expect(await screen.findByText('Navigateur inconnu')).toBeInTheDocument()
    expect(screen.getByText('Cette session')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Mot de passe actuel'), 'old password!')
    await userEvent.type(screen.getByLabelText(/Nouveau mot de passe/), 'new password!')
    await userEvent.click(screen.getByRole('button', { name: 'Changer le mot de passe' }))
    expect(await screen.findByRole('status')).toHaveTextContent('autres sessions sont fermées')
    expect(body).toEqual({ current_password: 'old password!', new_password: 'new password!' })
    await waitFor(() => expect(screen.queryByText('Navigateur inconnu')).toBeNull())
    expect(screen.getByLabelText('Mot de passe actuel')).toHaveValue('')
    expect(sent(spy)).toContain('POST /api/v1/me/password')
  })

  it('draws two session rows while the list loads, then the sessions', async () => {
    const hold = holdReplies()
    stubApi({ 'GET /api/v1/me/sessions': hold.reply([session('a', { current: true })]) })
    renderPage(<AccountPage me={ME} />)
    const sessions = screen.getByRole('region', { name: 'Sessions ouvertes' })
    expect(within(sessions).getByRole('list')).toHaveAttribute('aria-busy', 'true')
    expect(within(sessions).getAllByRole('listitem', { hidden: true })).toHaveLength(2)

    hold.release()
    expect(await screen.findByText('Cette session')).toBeInTheDocument()
    expect(within(sessions).getAllByRole('listitem')).toHaveLength(1)
  })

  it('says why a change is refused', async () => {
    stubApi({
      'GET /api/v1/me/sessions': () => ({ body: [session('a', { current: true })] }),
      'POST /api/v1/me/password': () => ({
        status: 403,
        body: { detail: 'mot de passe actuel incorrect' },
      }),
    })
    renderPage(<AccountPage me={ME} />)
    await userEvent.type(screen.getByLabelText('Mot de passe actuel'), 'wrong one!!')
    await userEvent.type(screen.getByLabelText(/Nouveau mot de passe/), 'new password!')
    await userEvent.click(screen.getByRole('button', { name: 'Changer le mot de passe' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Mot de passe actuel incorrect')
  })

  it('closes another session, never offering to close this one', async () => {
    let sessions = [session('a', { current: true }), session('b')]
    const spy = stubApi({
      'GET /api/v1/me/sessions': () => ({ body: sessions }),
      'DELETE /api/v1/me/sessions/*': (url) => {
        sessions = sessions.filter((s) => s.id !== url.pathname.split('/').pop())
        return { status: 204 }
      },
    })
    renderPage(<AccountPage me={ME} />)
    // One button: the current session has none.
    await userEvent.click(await screen.findByRole('button', { name: 'Fermer' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Fermer' })).toBeNull())
    expect(sent(spy)).toContain(`DELETE /api/v1/me/sessions/${'b'.padEnd(32, '0')}`)
  })
})
