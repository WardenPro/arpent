import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './base'

/**
 * Lot 10: the home page, Tarifs and the admin page (the demo account is the
 * admin). Both projects share that account, so nothing here counts rows.
 */
async function accessible(page: Page) {
  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
}

test('home: ask straight away, pick up the alerts', async ({ page }, info) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Bonjour Camille' })).toBeVisible()
  // e2e/server.py saved « La Ciotat » with alerts: its news are on the home page.
  const news = page.getByRole('region', { name: 'Nouveautés' })
  await expect(news.getByRole('link').first()).toBeVisible()
  // The saved search shows its first ads, not just its name.
  const searches = page.getByRole('region', { name: 'Vos recherches' })
  await expect(searches).toContainText('La Ciotat')
  await expect(searches.getByRole('article').first()).toBeVisible()
  // e2e/server.py kept demo002 before its price fell: the favourite says by how much.
  const favorites = page.getByRole('main').getByRole('region', { name: 'Favoris' })
  const cheaper = favorites
    .getByRole('article')
    .filter({ has: page.locator('a[href="/annonces/demo002"]') })
    .getByText(/^−[\d\s]+ € \(−9,1 %\) depuis l’ajout$/)
  const next = favorites.getByRole('button', { name: 'Favoris : suivants' })
  // Other specs keep ads in this account too, and a computer shows two at a time.
  await expect(async () => {
    if (!(await cheaper.isVisible()) && (await next.isVisible())) await next.click({ timeout: 500 })
    await expect(cheaper).toBeVisible({ timeout: 500 })
  }).toPass({ timeout: 10_000 })
  if (info.project.name === 'mobile') {
    // On a phone the ads are swiped sideways, in their block and not the page.
    const row = searches.getByRole('article').first().locator('..')
    expect(await row.evaluate((r) => r.scrollWidth > r.clientWidth)).toBe(true)
    const main = page.getByRole('main')
    expect(await main.evaluate((m) => m.scrollWidth - m.clientWidth)).toBeLessThanOrEqual(0)
  } else {
    // On a computer the four blocks share the window: nothing to scroll.
    const hidden = await page
      .getByRole('main')
      .evaluate((main) => main.scrollHeight - main.clientHeight)
    expect(hidden).toBeLessThanOrEqual(0)
  }
  await accessible(page)
  await page.getByLabel('Votre question').fill('Des appartements vue mer à La Ciotat ?')
  await page.getByRole('button', { name: 'Demander à l’assistant' }).click()
  await expect(page).toHaveURL(/\/chat\/[a-f0-9]{32}$/)
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
})

test('home: keep the account in the corner and a search with no results compact', async ({
  page,
  isMobile,
}) => {
  if (!isMobile) await page.setViewportSize({ width: 2560, height: 1272 })
  // Isolate the account's lists from other tests. Both searches and the
  // favourite's card still come from the demo listings.
  const now = Math.floor(Date.now() / 1000)
  const me = await (await page.request.get('/api/v1/me')).json()
  const lists = {
    me: { ...me, name: 'W'.repeat(80) },
    'me/searches': [
      { id: 'empty', name: 'Nancy', query: 'city=Nancy&price_max=1' },
      { id: 'full', name: 'La Ciotat', query: 'city=La+Ciotat' },
    ],
    'me/favorites': [
      { id: 'demo002', title: 'T4 vue mer', kind: 'for_sale', stage: 'to_review', note: '' },
    ],
    chats: Array.from({ length: 30 }, (_, i) => ({
      id: String(i).padStart(32, '0'),
      title: `Projet ${i}`,
      updated_at: now,
    })),
  }
  for (const [path, json] of Object.entries(lists)) {
    await page.route(`**/api/v1/${path}`, (route) => route.fulfill({ json }))
  }
  await page.goto('/')
  const searches = page.getByRole('region', { name: 'Vos recherches' })
  const favorites = page.getByRole('region', { name: 'Favoris' })
  const chats = page.getByRole('region', { name: 'Conversations' })
  await expect(searches.getByText('Aucune annonce pour l’instant.')).toBeVisible()
  await expect(favorites.getByRole('article')).toBeVisible()
  await expect(favorites.getByRole('link', { name: 'Suivre et comparer' })).toBeVisible()
  await expect(chats.getByRole('listitem')).toHaveCount(30)
  await expect(page.getByRole('region', { name: 'Nouveautés' })).toBeVisible()
  await page.evaluate(() => document.fonts.ready)

  const account = page.getByRole('link', { name: 'Voir mon compte' })
  await expect(account).toHaveText('W')
  await expect(account).toBeInViewport({ ratio: 1 })
  const corner = await account.evaluate((link) => {
    const { top, right } = link.getBoundingClientRect()
    return Math.max(top, innerWidth - right)
  })
  expect(corner).toBeLessThanOrEqual(24)
  const empty = await searches.boundingBox()
  expect(empty!.height).toBeLessThan(180)
  if (!isMobile) {
    const ad = await favorites.boundingBox()
    expect(ad!.x).toBe(empty!.x)
    expect(ad!.y).toBeGreaterThanOrEqual(empty!.y + empty!.height)
    expect(ad!.height).toBeLessThan(ad!.width / 2)
    expect((await chats.boundingBox())!.height).toBeGreaterThan(empty!.height + ad!.height)
  }

  await searches.getByRole('button', { name: 'La Ciotat' }).click()
  await expect(searches.getByRole('article').first()).toBeVisible()
  if (!isMobile) {
    expect((await searches.boundingBox())!.y).toBe(empty!.y)
    expect((await favorites.boundingBox())!.x).toBeGreaterThan(empty!.x)
    // At tablet width the long name must still leave the actions their own space.
    await page.setViewportSize({ width: 900, height: 900 })
    const main = page.getByRole('main')
    expect(await main.evaluate((m) => m.scrollWidth - m.clientWidth)).toBeLessThanOrEqual(0)
    await expect(account).toBeInViewport({ ratio: 1 })
  }
})

test('Tarifs shows the month', async ({ page }) => {
  await page.goto('/tarifs')
  await expect(page.getByRole('heading', { name: 'Tarifs' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Votre mois' })).toContainText('Remise à zéro')
  await accessible(page)
})

test('admin: accounts, an invitation made and revoked, the service status', async ({
  page,
}, info) => {
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'Administration' })).toBeVisible()
  await expect(page.getByRole('table').getByText('demo@arpent.test')).toBeVisible()
  await expect(page.getByLabel('Désactivé : demo@arpent.test')).toBeDisabled()
  await expect(page.getByText(/Serveur MCP \(\d+ outils\)/)).toBeVisible()
  await expect(page.getByText(/^Relus aujourd’hui : 11 favoris et 4 zones/)).toBeVisible()
  // Never wider than the screen: on a phone that zooms the page out and puts
  // dialogs beyond reach (it happened with a long address in the table).
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)

  const email = `ami-${info.project.name}-${Date.now()}@exemple.fr`
  await page.getByRole('main').getByRole('button', { name: 'Inviter un proche' }).click()
  const dialog = page.getByRole('dialog', { name: 'Inviter un proche' })
  await dialog.getByLabel(/E-mail/).fill(email)
  await dialog.getByRole('button', { name: 'Créer le lien' }).click()
  await expect(dialog.getByLabel('Lien d’invitation')).toHaveValue(/\/invitation\//)
  await dialog.getByRole('button', { name: 'Fermer' }).click()
  const invites = page.getByRole('region', { name: 'Invitations en attente' })
  const row = invites.getByRole('listitem').filter({ hasText: email })
  await expect(row).toBeVisible()
  await accessible(page)
  await row.getByRole('button', { name: 'Révoquer' }).click()
  await expect(row).toHaveCount(0)
})

test('admin: a BrightData password is saved encrypted, never shown again, then cleared', async ({
  page,
}, info) => {
  // Each project its own field: both run at once on the same demo vault. A
  // lone zone password never turns live search on for the other scenarios.
  const label =
    info.project.name === 'mobile'
      ? 'Mot de passe de la zone résidentielle'
      : 'Mot de passe de la zone datacenter'
  const secret = `e2e-${info.project.name}-${Date.now()}`
  await page.goto('/admin')
  const panel = page.getByRole('region', { name: 'BrightData' })
  await panel.getByLabel(label, { exact: true }).fill(secret)
  await panel.getByRole('button', { name: 'Enregistrer' }).click()
  await expect(panel.getByText('Enregistré.')).toBeVisible()
  await page.reload()
  await expect(panel.getByLabel(label, { exact: true })).toHaveAttribute(
    'placeholder',
    `configuré · …${secret.slice(-4)}`,
  )
  await expect(panel.getByLabel(label, { exact: true })).toHaveValue('')
  expect(await page.content()).not.toContain(secret)
  await accessible(page)
  await panel.getByRole('button', { name: `Effacer : ${label}` }).click()
  await panel.getByRole('button', { name: 'Enregistrer' }).click()
  await expect(panel.getByLabel(label, { exact: true })).toHaveAttribute(
    'placeholder',
    'non configuré',
  )
})
