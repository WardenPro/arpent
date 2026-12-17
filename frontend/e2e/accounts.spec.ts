import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import { DEMO } from './demo'

/** Lot 3 scenarios, from a signed-out browser. */
test.use({ storageState: { cookies: [], origins: [] } })

test('signed out: every page is the login page, and it is accessible', async ({ page }) => {
  await page.goto('/annonces?city=Nancy')
  await expect(page.getByRole('heading', { name: 'Connexion' })).toBeVisible()
  expect((await page.request.get('/api/v1/listings')).status()).toBe(401)
  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('wrong password, then the page that was asked for', async ({ page }) => {
  await page.goto('/annonces?city=Nancy')
  await page.getByLabel('E-mail').fill(DEMO.email)
  await page.getByLabel('Mot de passe').fill('not the password')
  await page.getByRole('button', { name: 'Se connecter' }).click()
  await expect(page.getByRole('alert')).toHaveText('E-mail ou mot de passe incorrect')
  await page.getByLabel('Mot de passe').fill(DEMO.password)
  await page.getByRole('button', { name: 'Se connecter' }).click()
  await expect(page).toHaveURL(/city=Nancy/)
  await expect(page.getByRole('article').first()).toContainText('Nancy')
})

test('the admin invites a friend, who registers and has an empty space of their own', async ({
  page,
  browser,
}) => {
  test.skip((page.viewportSize()?.width ?? 1440) < 768, 'the rail is folded on phones')
  await page.goto('/annonces')
  await page.getByLabel('E-mail').fill(DEMO.email)
  await page.getByLabel('Mot de passe').fill(DEMO.password)
  await page.getByRole('button', { name: 'Se connecter' }).click()
  await expect(page.getByRole('heading', { name: 'Explorer les annonces' })).toBeVisible()
  // Through the API, so the test does not depend on what other specs liked.
  const me = (await (await page.request.get('/api/v1/me')).json()) as { csrf_token: string }
  const fav = { id: 'demo000', title: 'T1', price: 1, kind: 'for_sale' }
  const put = await page.request.put('/api/v1/me/favorites/demo000', {
    data: fav,
    headers: { 'X-CSRF-Token': me.csrf_token },
  })
  expect(put.status()).toBe(204)
  const forged = await page.request.put('/api/v1/me/favorites/demo000', { data: fav })
  expect(forged.status()).toBe(403)
  await page.getByRole('button', { name: 'Déplier la barre latérale' }).click()
  await page.getByRole('button', { name: 'Inviter un proche' }).click()
  await page.getByRole('button', { name: 'Créer le lien' }).click()
  const link = await page.getByLabel('Lien d’invitation').inputValue()
  const path = new URL(link).pathname

  const friend = await browser.newContext()
  const tab = await friend.newPage()
  await tab.goto(path)
  await tab.getByLabel('E-mail').fill(`ami-${Date.now()}@arpent.test`)
  await tab.getByLabel('Prénom ou pseudo').fill('Ami')
  await tab.getByLabel(/Mot de passe/).fill('a long friend password')
  await tab.getByRole('button', { name: 'Créer mon compte' }).click()
  await expect(tab.getByRole('heading', { name: 'Explorer les annonces' })).toBeVisible()
  // The admin's favourite is not the friend's.
  await tab.getByRole('button', { name: 'Déplier la barre latérale' }).click()
  await expect(tab.getByText('Aucun favori.')).toBeVisible()
  await tab.goto(path)
  await tab.getByRole('button', { name: 'Déplier la barre latérale' }).click()
  await tab.getByRole('button', { name: 'Se déconnecter' }).click()
  // Wait for the logout to land: navigating sooner can beat the request, and
  // a live session sends the used invite link on to /annonces.
  await expect(tab.getByRole('button', { name: 'Se connecter' })).toBeVisible()
  await tab.goto(path)
  await expect(tab.getByRole('heading', { name: 'Invitation invalide' })).toBeVisible()
  await friend.close()
})

test('a friend changes their password, then is locked out and reset by the admin', async ({
  page,
  browser,
}) => {
  test.skip((page.viewportSize()?.width ?? 1440) < 768, 'the rail is folded on phones')
  // The admin, through the API: an invite for a fresh account of this test only.
  await page.goto('/annonces')
  await page.getByLabel('E-mail').fill(DEMO.email)
  await page.getByLabel('Mot de passe').fill(DEMO.password)
  await page.getByRole('button', { name: 'Se connecter' }).click()
  await expect(page.getByRole('heading', { name: 'Explorer les annonces' })).toBeVisible()
  const admin = (await (await page.request.get('/api/v1/me')).json()) as { csrf_token: string }
  const invite = await page.request.post('/api/v1/admin/invites', {
    data: { days: 1 },
    headers: { 'X-CSRF-Token': admin.csrf_token },
  })
  const token = ((await invite.json()) as { token: string }).token
  const email = `mdp-${Date.now()}@arpent.test`

  // Two places signed in: the laptop and the phone.
  const laptop = await browser.newContext()
  const phone = await browser.newContext()
  const reg = await laptop.request.post('/api/v1/auth/register', {
    data: { token, email, name: 'Ami', password: 'first friend password' },
  })
  expect(reg.status()).toBe(200)
  await phone.request.post('/api/v1/auth/login', {
    data: { email, password: 'first friend password' },
  })
  const tab = await laptop.newPage()
  await tab.goto('/compte')
  await expect(tab.getByRole('heading', { name: 'Mon compte' })).toBeVisible()
  await expect(tab.getByRole('button', { name: 'Fermer' })).toHaveCount(1) // the phone
  await tab.getByLabel('Mot de passe actuel').fill('first friend password')
  await tab.getByLabel(/Nouveau mot de passe/).fill('second friend password')
  await tab.getByRole('button', { name: 'Changer le mot de passe' }).click()
  await expect(tab.getByRole('status')).toContainText('autres sessions sont fermées')
  await expect(tab.getByRole('button', { name: 'Fermer' })).toHaveCount(0)
  expect((await phone.request.get('/api/v1/me')).status()).toBe(401)

  // Forgotten: the admin makes a reset link from the accounts table.
  await page.goto('/admin')
  await page.getByRole('button', { name: `Lien de réinitialisation pour ${email}` }).click()
  await page.getByRole('button', { name: 'Créer le lien' }).click()
  const link = await page.getByRole('textbox', { name: 'Lien de réinitialisation' }).inputValue()
  const fresh = await browser.newContext()
  const reset = await fresh.newPage()
  await reset.goto(new URL(link).pathname)
  await expect(reset.getByLabel('E-mail')).toHaveValue(email)
  await reset.getByLabel(/Mot de passe/).fill('third friend password')
  await reset.getByRole('button', { name: 'Enregistrer et me connecter' }).click()
  await expect(reset.getByRole('heading', { name: 'Mon compte' })).toBeVisible()
  // Every earlier session ended with the reset.
  expect((await laptop.request.get('/api/v1/me')).status()).toBe(401)
  const axe = await new AxeBuilder({ page: reset }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
  for (const c of [laptop, phone, fresh]) await c.close()
})
