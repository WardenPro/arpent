import type { Browser, BrowserContextOptions, Page } from '@playwright/test'
import { expect } from './base'

/**
 * A page signed in to an account of the test's own, invited by the demo's
 * admin: the demo account is shared by every spec, and some look at its
 * favourites or its alerts. Close its context when done. Subscribed, as the
 * demo's own is; `subscribed: false` for the free account an invite makes.
 */
export async function ownAccount(
  admin: Page,
  browser: Browser,
  options: BrowserContextOptions,
  { subscribed = true } = {},
): Promise<Page> {
  const me = (await (await admin.request.get('/api/v1/me')).json()) as { csrf_token: string }
  const invite = await admin.request.post('/api/v1/admin/invites', {
    data: { days: 1 },
    headers: { 'X-CSRF-Token': me.csrf_token },
  })
  const { token } = (await invite.json()) as { token: string }
  const friend = await browser.newContext({ ...options, storageState: undefined })
  const email = `ami-${Date.now()}-${Math.random().toString(36).slice(2)}@arpent.test`
  const made = await friend.request.post('/api/v1/auth/register', {
    data: { token, email, name: 'Ami', password: 'a long friend password' },
  })
  expect(made.status()).toBe(200)
  if (subscribed) {
    const { id } = (await made.json()) as { id: string }
    const opened = await admin.request.patch(`/api/v1/admin/users/${id}`, {
      data: { subscribed },
      headers: { 'X-CSRF-Token': me.csrf_token },
    })
    expect(opened.status()).toBe(200)
  }
  return friend.newPage()
}
