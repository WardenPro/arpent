import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useNavigate } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { Conversations } from '../features/home/Conversations'
import { holdReplies, ME, renderPage, sent, stubApi } from '../test/utils'
import { Sidebar } from './Sidebar'

const chat = (id: string) => ({
  id,
  title: 'Cherche-moi un appartement',
  created_at: 1,
  updated_at: 1,
  pending: false,
})
const DELETE = 'DELETE /api/v1/chats/a'
const bins = () => screen.findAllByRole('button', { name: 'Supprimer Cherche-moi un appartement' })
const links = () =>
  screen
    .queryAllByRole('link', { name: /Cherche-moi un appartement/ })
    .map((a) => a.getAttribute('href'))

/** Two conversations with the same question; « a » can be deleted. */
function stub() {
  let chats = [chat('a'), chat('b')]
  return stubApi({
    'GET /api/v1/chats': () => ({ body: chats }),
    'DELETE /api/v1/chats/*': (url) => {
      chats = chats.filter((c) => !url.pathname.endsWith(`/${c.id}`))
      return { status: 204 }
    },
  })
}
const settle = () => act(() => new Promise<void>((resolve) => setTimeout(resolve, 20)))
const rail = <Sidebar me={ME} collapsed={false} onToggle={() => {}} />

describe('DeleteChat', () => {
  it('deletes the chosen conversation once confirmed, and only that one', async () => {
    const spy = stub()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderPage(<Conversations />)
    await userEvent.click((await bins())[0]!)
    expect(confirm).toHaveBeenCalledWith(
      'Supprimer « Cherche-moi un appartement » ? La conversation sera effacée définitivement.',
    )
    expect(sent(spy)).not.toContain(DELETE)
    confirm.mockReturnValue(true)
    await userEvent.click((await bins())[0]!)
    await waitFor(() => expect(links()).toEqual(['/chat/b']))
    expect(sent(spy).filter((r) => r.startsWith('DELETE'))).toEqual([DELETE])
  })

  it('takes the row away without waiting for the list, and asks for it again', async () => {
    const hold = holdReplies()
    let asked = 0
    stubApi({
      'GET /api/v1/chats': () =>
        ++asked === 1 ? { body: [chat('a'), chat('b')] } : hold.reply([chat('b')])(),
      'DELETE /api/v1/chats/*': () => ({ status: 204 }),
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderPage(<Conversations />)
    await userEvent.click((await bins())[0]!)
    await waitFor(() => expect(links()).toEqual(['/chat/b']))
    await waitFor(() => expect(asked).toBe(2))
    hold.release()
  })

  it.each([
    ['/chat/a', '/chat'],
    ['/chat/b', '/chat/b'],
  ])('from the rail, on %s, leads to %s', async (path, end) => {
    const spy = stub()
    const asked = (what: string) => sent(spy).filter((r) => r === `GET /api/v1/${what}`).length
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const { location } = renderPage(rail, { path })
    await userEvent.click((await bins())[0]!)
    await waitFor(() => expect(asked('chats')).toBe(2))
    // The router moves in a transition, drawn after the list: let it end.
    await settle()
    expect(links()).toEqual(['/chat/b'])
    expect(location.current).toBe(end)
    // Only the conversations are asked for again.
    expect(asked('me/favorites')).toBe(1)
  })

  it('does not leave the deleted conversation behind « Précédent »', async () => {
    stub()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    function Back() {
      const navigate = useNavigate()
      return <button onClick={() => void navigate(-1)}>Précédent</button>
    }
    const { location } = renderPage(
      <>
        {rail}
        <Back />
      </>,
      { path: '/annonces' },
    )
    await bins()
    await userEvent.click(screen.getAllByRole('link', { name: 'Cherche-moi un appartement' })[0]!)
    expect(location.current).toBe('/chat/a')
    await userEvent.click((await bins())[0]!)
    await waitFor(() => expect(location.current).toBe('/chat'))
    await userEvent.click(screen.getByRole('button', { name: 'Précédent' }))
    expect(location.current).toBe('/annonces')
  })

  it('waits for the answer before deleting again', async () => {
    const hold = holdReplies()
    stubApi({
      'GET /api/v1/chats': () => ({ body: [chat('a')] }),
      'DELETE /api/v1/chats/*': hold.reply(null),
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderPage(<Conversations />)
    const [bin] = await bins()
    await userEvent.click(bin!)
    await waitFor(() => expect(bin).toBeDisabled())
    hold.release()
  })

  it('keeps the conversation and says so when it could not be deleted', async () => {
    stubApi({
      'GET /api/v1/chats': () => ({ body: [chat('a')] }),
      'DELETE /api/v1/chats/*': () => ({ status: 500, body: {} }),
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const alert = vi.spyOn(window, 'alert').mockImplementation(() => {})
    renderPage(<Conversations />)
    await userEvent.click((await bins())[0]!)
    await waitFor(() => expect(alert).toHaveBeenCalledWith('Suppression impossible. Réessayez.'))
    expect(links()).toEqual(['/chat/a'])
  })
})
