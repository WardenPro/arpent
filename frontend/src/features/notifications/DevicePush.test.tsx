import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { keyBytes, useKeepPushKey } from '../../api/push'
import { renderPage, sent, stubApi } from '../../test/utils'
import { DevicePush } from './DevicePush'

// A dummy VAPID public key: 65 bytes in base64url, low entropy on purpose.
const KEY = 'B'.repeat(87)
const OLD_KEY = 'A'.repeat(87)
const ENDPOINT = 'https://fcm.googleapis.com/fcm/send/abc'

/** A browser with the Push API: one registration, one subscription at most,
 *  made with `madeWith` when it already exists. */
function browser({
  subscribed = false,
  permission = 'default' as NotificationPermission,
  madeWith = KEY,
} = {}) {
  type Sub = {
    endpoint: string
    options: { applicationServerKey: ArrayBuffer }
    toJSON: () => unknown
    unsubscribe: () => Promise<boolean>
  }
  let sub: Sub | null = null
  const makeSub = (key = KEY): Sub => ({
    endpoint: ENDPOINT,
    options: { applicationServerKey: keyBytes(key).buffer },
    toJSON: () => ({ endpoint: ENDPOINT, keys: { p256dh: 'p'.repeat(40), auth: 'a'.repeat(16) } }),
    unsubscribe: vi.fn(async () => {
      sub = null
      return true
    }),
  })
  if (subscribed) sub = makeSub(madeWith)
  const subscribe = vi.fn(async () => (sub = makeSub()))
  const reg = { pushManager: { getSubscription: async () => sub, subscribe } }
  const register = vi.fn(async () => reg)
  vi.stubGlobal('PushManager', class {})
  const requestPermission = vi.fn(async () => 'granted')
  vi.stubGlobal('Notification', { permission, requestPermission })
  Object.defineProperty(navigator, 'serviceWorker', {
    configurable: true,
    value: {
      getRegistration: async () => (sub ? reg : undefined),
      register,
      ready: Promise.resolve(reg),
    },
  })
  return { subscribe, register, requestPermission, current: () => sub }
}

function KeepKey() {
  useKeepPushKey()
  return null
}

afterEach(() => {
  vi.unstubAllGlobals()
  Reflect.deleteProperty(navigator, 'serviceWorker')
})

describe('DevicePush', () => {
  it('asks, subscribes with the server key and sends the subscription', async () => {
    const b = browser()
    const spy = stubApi({
      'GET /api/v1/push': () => ({ body: { public_key: KEY } }),
      'POST /api/v1/push/subscriptions': async (_u, req) => {
        expect(await req.json()).toEqual({
          endpoint: ENDPOINT,
          keys: { p256dh: 'p'.repeat(40), auth: 'a'.repeat(16) },
        })
        return { status: 204 }
      },
      'POST /api/v1/push/unsubscribe': () => ({ status: 204 }),
    })
    renderPage(<DevicePush />)
    await userEvent.click(await screen.findByRole('button', { name: 'Activer' }))
    expect(await screen.findByRole('button', { name: 'Désactiver' })).toBeInTheDocument()
    expect(b.requestPermission).toHaveBeenCalledOnce()
    expect(b.register).toHaveBeenCalledWith('/sw.js')
    expect(b.subscribe).toHaveBeenCalledWith({
      userVisibleOnly: true,
      applicationServerKey: keyBytes(KEY),
    })
    await userEvent.click(screen.getByRole('button', { name: 'Désactiver' }))
    expect(await screen.findByRole('button', { name: 'Activer' })).toBeInTheDocument()
    expect(sent(spy)).toContain('POST /api/v1/push/unsubscribe')
  })

  it('stays off when the person refuses, and says when the browser blocks it', async () => {
    const b = browser()
    b.requestPermission.mockResolvedValueOnce('denied')
    stubApi({ 'GET /api/v1/push': () => ({ body: { public_key: KEY } }) })
    renderPage(<DevicePush />)
    await userEvent.click(await screen.findByRole('button', { name: 'Activer' }))
    await waitFor(() => expect(b.subscribe).not.toHaveBeenCalled())
    expect(screen.getByRole('button', { name: 'Activer' })).toBeEnabled()
  })

  it('names each reason it cannot', async () => {
    browser({ permission: 'denied' })
    stubApi({ 'GET /api/v1/push': () => ({ body: { public_key: KEY } }) })
    const { unmount } = renderPage(<DevicePush />)
    expect(await screen.findByText(/bloquées pour ce site/)).toBeInTheDocument()
    unmount()

    stubApi({ 'GET /api/v1/push': () => ({ body: { public_key: null } }) })
    const second = renderPage(<DevicePush />)
    expect(await screen.findByText(/pas encore configurées/)).toBeInTheDocument()
    second.unmount()

    vi.unstubAllGlobals()
    Reflect.deleteProperty(navigator, 'serviceWorker')
    renderPage(<DevicePush />)
    expect(screen.getByText(/ajoutez d’abord le site à l’écran d’accueil/)).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('shows a refused subscription', async () => {
    browser({ subscribed: false })
    stubApi({
      'GET /api/v1/push': () => ({ body: { public_key: KEY } }),
      'POST /api/v1/push/subscriptions': () => ({
        status: 400,
        body: { detail: 'service de notifications inconnu' },
      }),
    })
    renderPage(<DevicePush />)
    await userEvent.click(await screen.findByRole('button', { name: 'Activer' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('service de notifications inconnu')
  })

  it('makes again a subscription the server’s new key would not reach', async () => {
    const b = browser({ subscribed: true, permission: 'granted', madeWith: OLD_KEY })
    const old = b.current()
    const spy = stubApi({
      'GET /api/v1/push': () => ({ body: { public_key: KEY } }),
      'POST /api/v1/push/unsubscribe': () => ({ status: 204 }),
      'POST /api/v1/push/subscriptions': () => ({ status: 204 }),
    })
    renderPage(<KeepKey />)
    await waitFor(() => expect(sent(spy)).toContain('POST /api/v1/push/subscriptions'))
    expect(sent(spy)).toEqual([
      'GET /api/v1/push',
      'POST /api/v1/push/unsubscribe',
      'POST /api/v1/push/subscriptions',
    ])
    expect(old?.unsubscribe).toHaveBeenCalledOnce()
    expect(b.subscribe).toHaveBeenCalledWith({
      userVisibleOnly: true,
      applicationServerKey: keyBytes(KEY),
    })
  })

  it('leaves a subscription made with the current key alone, and asks nothing without one', async () => {
    const b = browser({ subscribed: true, permission: 'granted' })
    const spy = stubApi({ 'GET /api/v1/push': () => ({ body: { public_key: KEY } }) })
    const { unmount } = renderPage(<KeepKey />)
    await waitFor(() => expect(sent(spy)).toEqual(['GET /api/v1/push']))
    expect(b.subscribe).not.toHaveBeenCalled()
    unmount()

    browser({ subscribed: false, permission: 'granted' })
    const quiet = stubApi({ 'GET /api/v1/push': () => ({ body: { public_key: KEY } }) })
    renderPage(<KeepKey />)
    await new Promise((r) => setTimeout(r, 50))
    expect(sent(quiet)).toEqual([])
  })
})
