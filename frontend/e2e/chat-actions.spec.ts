import AxeBuilder from '@axe-core/playwright'
import type { BrowserContext, Page } from '@playwright/test'
import { expect, test } from './base'

/**
 * What the assistant does when asked in the chat (e2e/server.py, ASK_SCRIPTS):
 * the model is scripted, the favourite and the alert are real. An account of
 * this test's own: the demo account's favourites and alerts belong to other specs.
 */
async function ownAccount(admin: Page, friend: BrowserContext) {
  const me = (await (await admin.request.get('/api/v1/me')).json()) as { csrf_token: string }
  const invite = await admin.request.post('/api/v1/admin/invites', {
    data: { days: 1 },
    headers: { 'X-CSRF-Token': me.csrf_token },
  })
  const { token } = (await invite.json()) as { token: string }
  const email = `actions-${Date.now()}-${Math.random().toString(36).slice(2)}@arpent.test`
  const made = await friend.request.post('/api/v1/auth/register', {
    data: { token, email, name: 'Ami', password: 'a long friend password' },
  })
  expect(made.status()).toBe(200)
}

const ids = async (page: Page, what: 'favorites' | 'searches') =>
  ((await (await page.request.get(`/api/v1/me/${what}`)).json()) as { id: string }[]).map(
    (x) => x.id,
  )

test('« ajoute aux favoris », « crée une alerte »: done, shown, and undone from the chat', async ({
  page: admin,
  browser,
  contextOptions,
  viewport,
}) => {
  const friend = await browser.newContext({ ...contextOptions, viewport, storageState: undefined })
  await ownAccount(admin, friend)
  const page = await friend.newPage()
  const say = async (text: string) => {
    await page.getByLabel('Votre message').fill(text)
    await page.getByRole('button', { name: 'Envoyer' }).click()
  }
  await page.goto('/chat')

  // A favourite: the card, and the sidebar without a reload.
  await say('Ajoute la première à mes favoris')
  const favorite = page.getByRole('group', { name: /^Action : / }).first()
  await expect(favorite.getByRole('status')).toHaveText('Ajoutée à vos favoris')
  await expect(favorite.getByRole('link', { name: 'Voir l’annonce' })).toHaveAttribute(
    'href',
    '/annonces/demo002',
  )
  await expect.poll(() => ids(page, 'favorites')).toEqual(['demo002'])
  const wide = (viewport?.width ?? 1440) >= 768
  const inSidebar = page.getByRole('complementary').locator('a[href="/annonces/demo002"]')
  if (wide) {
    await page.getByRole('button', { name: 'Déplier la barre latérale' }).click()
    await expect(inSidebar).toBeVisible()
  }

  // Taking it away is only proposed: the click does it.
  await say('Retire-la')
  const removal = page.getByRole('group', { name: /^Action : / }).nth(1)
  await expect(removal.getByRole('status')).toHaveText('Retirer cette annonce de vos favoris ?')
  await expect.poll(() => ids(page, 'favorites')).toEqual(['demo002'])
  await removal.getByRole('button', { name: 'Retirer' }).click()
  await expect(removal.getByRole('status')).toHaveText('Retirée de vos favoris')
  await expect(favorite.getByRole('status')).toHaveText('Cette annonce n’est plus dans vos favoris')
  if (wide) await expect(inSidebar).toHaveCount(0)
  await expect.poll(() => ids(page, 'favorites')).toEqual([])

  // An alert, in the explorer's own URL; « Annuler » really deletes it.
  await say('Crée une alerte sur cette recherche')
  const alert = page.getByRole('group', { name: 'Action : Appartement vue mer, La Ciotat' })
  await expect(alert.getByRole('status')).toHaveText('Alerte créée')
  await expect(alert.getByRole('link', { name: 'Voir la recherche' })).toHaveAttribute(
    'href',
    '/annonces?city=La+Ciotat&property_type=apartment&q=vue+mer',
  )
  await expect.poll(() => ids(page, 'searches')).toHaveLength(1)
  const axe = await new AxeBuilder({ page }).include('[role=group][aria-label^="Action"]').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
  // Reloaded, the stored card still undoes it.
  await page.reload()
  await alert.getByRole('button', { name: 'Annuler' }).click()
  await expect(alert.getByRole('status')).toHaveText('Cette recherche n’est plus enregistrée')
  await expect.poll(() => ids(page, 'searches')).toEqual([])
  await friend.close()
})
