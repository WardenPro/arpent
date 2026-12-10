import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'
import { api, done, unwrap } from './client'

/**
 * Push notifications on this device: the browser asks the person, subscribes
 * with its push service using the site's VAPID key, and the subscription goes
 * to `/api/v1/push` for the worker to send to (arpent/worker/push.py).
 */
export type DevicePush =
  | 'loading'
  | 'unsupported' // no service worker / Push API (iPhone: install the site first)
  | 'unconfigured' // the server has no VAPID key
  | 'denied' // the person refused, only the browser's settings can undo it
  | 'off'
  | 'on'

const SW = '/sw.js'

export function supported(): boolean {
  return (
    typeof navigator !== 'undefined' &&
    'serviceWorker' in navigator &&
    typeof window !== 'undefined' &&
    'PushManager' in window &&
    'Notification' in window
  )
}

/** base64url → the bytes `applicationServerKey` wants. */
export function keyBytes(b64url: string): Uint8Array<ArrayBuffer> {
  const b64 = (b64url + '='.repeat((4 - (b64url.length % 4)) % 4))
    .replace(/-/g, '+')
    .replace(/_/g, '/')
  const raw = atob(b64)
  const out = new Uint8Array(new ArrayBuffer(raw.length))
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i)
  return out
}

async function existing(): Promise<PushSubscription | null> {
  const reg = await navigator.serviceWorker.getRegistration(SW)
  return reg ? reg.pushManager.getSubscription() : null
}

/**
 * Whether `sub` was made with this VAPID key. After the server's key changes,
 * the push service refuses what the worker signs for an old subscription, so
 * it must be made again. A browser that does not say is taken at its word.
 */
export function sameKey(sub: PushSubscription, publicKey: string): boolean {
  const had = (sub.options as PushSubscriptionOptions | undefined)?.applicationServerKey
  if (!had) return true
  const a = new Uint8Array(had)
  const b = keyBytes(publicKey)
  return a.length === b.length && a.every((v, i) => v === b[i])
}

/** This device's subscription for `publicKey`: its own when made with that
 *  key, else a new one, the old one dropped here and on the server. */
async function subscription(
  reg: ServiceWorkerRegistration,
  publicKey: string,
): Promise<PushSubscription> {
  const current = await reg.pushManager.getSubscription()
  if (current && sameKey(current, publicKey)) return current
  if (current) {
    await done(
      api.POST('/api/v1/push/unsubscribe', { body: { endpoint: current.endpoint } }),
    ).catch(() => undefined) // already gone on the server: nothing to undo
    await current.unsubscribe()
  }
  return reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: keyBytes(publicKey),
  })
}

async function save(sub: PushSubscription): Promise<void> {
  const { endpoint, keys } = sub.toJSON()
  await done(
    api.POST('/api/v1/push/subscriptions', {
      body: {
        endpoint: endpoint ?? '',
        keys: { p256dh: keys?.p256dh ?? '', auth: keys?.auth ?? '' },
      },
    }),
  )
}

/**
 * A device that turned notifications on keeps getting them after the server's
 * key changed, without a visit to the notifications page. Mounted once for a
 * signed-in person; on a device with no subscription it sends no request.
 */
export function useKeepPushKey(): void {
  const client = useQueryClient()
  useEffect(() => {
    if (!supported() || Notification.permission !== 'granted') return
    let live = true
    void (async () => {
      const reg = await navigator.serviceWorker.getRegistration(SW)
      const current = reg ? await reg.pushManager.getSubscription() : null
      if (!reg || !current || !live) return
      const { public_key } = await client.fetchQuery({
        queryKey: ['push'],
        queryFn: () => unwrap(api.GET('/api/v1/push')),
      })
      if (!public_key || sameKey(current, public_key) || !live) return
      await save(await subscription(reg, public_key))
    })().catch(() => undefined) // the notifications page says what went wrong
    return () => {
      live = false
    }
  }, [client])
}

export function useDevicePush() {
  const key = useQuery({
    queryKey: ['push'],
    queryFn: () => unwrap(api.GET('/api/v1/push')),
    enabled: supported(),
  })
  const publicKey = key.data?.public_key ?? null
  const [subscribed, setSubscribed] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!supported()) return
    let live = true
    existing()
      .then((sub) => live && setSubscribed(sub !== null))
      .catch(() => live && setSubscribed(false))
    return () => {
      live = false
    }
  }, [])

  let state: DevicePush
  if (!supported()) state = 'unsupported'
  else if (key.isPending || subscribed === null) state = 'loading'
  else if (!publicKey) state = 'unconfigured'
  else if (subscribed) state = 'on'
  else if (Notification.permission === 'denied') state = 'denied'
  else state = 'off'

  const enable = useCallback(async () => {
    if (!publicKey) return
    setBusy(true)
    setError(null)
    try {
      if ((await Notification.requestPermission()) !== 'granted') {
        setSubscribed(false)
        return
      }
      const reg = await navigator.serviceWorker.register(SW)
      await navigator.serviceWorker.ready
      await save(await subscription(reg, publicKey))
      setSubscribed(true)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Activation impossible.')
    } finally {
      setBusy(false)
    }
  }, [publicKey])

  const disable = useCallback(async () => {
    setBusy(true)
    setError(null)
    try {
      const sub = await existing()
      if (sub) {
        await done(api.POST('/api/v1/push/unsubscribe', { body: { endpoint: sub.endpoint } }))
        await sub.unsubscribe()
      }
      setSubscribed(false)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Désactivation impossible.')
    } finally {
      setBusy(false)
    }
  }, [])

  return { state, busy, error, enable, disable }
}
