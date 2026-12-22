import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { ownAccount } from './account'
import { expect, test } from './base'

/**
 * « Compare ces deux appartements » (e2e/server.py, ASK_SCRIPTS): the model is
 * scripted, the ads, their figures and the refusal are real. An account of this
 * test's own, whose favourites are known: none, then one.
 */
const axe = async (page: Page) => {
  const { violations } = await new AxeBuilder({ page }).analyze()
  expect(violations, JSON.stringify(violations, null, 2)).toEqual([])
}

/** The page itself never scrolls sideways: the table does. */
const fits = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)

test('compare from the chat, after a search, then reload, open it whole and come back', async ({
  page: admin,
  browser,
  contextOptions,
  viewport,
}) => {
  const page = await ownAccount(admin, browser, { ...contextOptions, viewport })
  const say = async (text: string) => {
    await page.getByLabel('Votre message').fill(text)
    await page.getByRole('button', { name: 'Envoyer' }).click()
  }
  const line = (name: RegExp) =>
    page.getByRole('row').filter({ has: page.getByRole('rowheader', { name }) })
  await page.goto('/chat')
  await say('Trouve moi des appartements vus mer à la Ciotat')
  await expect(page.getByRole('region', { name: 'Annonces à La Ciotat' })).toBeVisible()
  await say('Lequel est le mieux entre le 1 et le 3 ?')

  // The figures of the table are those the answer comments on.
  await expect(page.getByRole('heading', { name: '2 ventes comparées' })).toBeVisible()
  await expect(page.getByText(/27\s600\s€ de moins/)).toBeVisible()
  await expect(page.getByRole('columnheader')).toHaveCount(2)
  await expect(line(/^Prix$/).getByRole('cell')).toHaveText([/464\s400/, /436\s800.*Le plus bas/])
  await expect(line(/^Prix au m²/).getByRole('cell')).toHaveText([/4\s940/, /4\s160/])
  await expect(line(/^Écart au marché/).getByRole('cell')).toHaveText([/^6 % sous/, /^21 % sous/])
  await expect(line(/^Mensualité/)).toContainText('€/mois')
  await expect(line(/^Risques/)).toContainText('argiles')
  // Not favourites: nothing of the reader's own.
  await expect(line(/^Étape/)).toHaveCount(0)

  // Kept since, one of them: its stage and its note show, the other's do not.
  const { csrf_token } = (await (await page.request.get('/api/v1/me')).json()) as {
    csrf_token: string
  }
  const headers = { 'X-CSRF-Token': csrf_token }
  const favorite = '/api/v1/me/favorites/demo004'
  await page.request.put(favorite, { headers, data: { id: 'demo004', kind: 'for_sale' } })
  await page.request.patch(favorite, { headers, data: { note: 'Voir la cave' } })
  await page.reload()
  await expect(line(/^Votre note/).getByRole('cell')).toHaveText([
    'Pas dans vos favoris',
    'Voir la cave',
  ])
  expect(await fits(page)).toBe(true)
  await axe(page)

  await page.getByRole('link', { name: 'Ouvrir la comparaison' }).click()
  await expect(page).toHaveURL(/\/favoris\/comparer\?biens=demo002,demo004$/)
  await expect(line(/^Votre note/)).toContainText('Voir la cave')
  await expect(line(/^Gare/).getByRole('cell').first()).toContainText('km')
  await axe(page)
  await page.getByRole('link', { name: 'Retour à la conversation' }).click()
  await expect(page.getByRole('heading', { name: '2 ventes comparées' })).toBeVisible()
  await page.context().close()
})

test('rentals compare on their rent, a sale and a rental do not', async ({ page, isMobile }) => {
  await page.goto('/chat')
  await page.getByLabel('Votre message').fill('Compare ces trois locations')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByRole('heading', { name: '3 locations comparées' })).toBeVisible()
  await expect(page.getByRole('rowheader', { name: 'Loyer', exact: true })).toBeVisible()
  // On a phone the last ad is reached by scrolling the table, its labels staying in place.
  const table = page.getByRole('group', { name: 'Tableau comparatif' })
  const over = await table.evaluate((el) => el.scrollWidth - el.clientWidth)
  if (isMobile) {
    expect(over).toBeGreaterThan(0)
    await table.evaluate((el) => {
      el.scrollIntoView({ block: 'start' })
      el.scrollLeft = el.scrollWidth
    })
    await expect(page.getByRole('columnheader').last()).toBeInViewport({ ratio: 0.5 })
  } else expect(over).toBe(0)
  expect(await fits(page)).toBe(true)

  await page.getByLabel('Votre message').fill('Compare la vente et la location')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByText(/un prix d’achat ne se compare pas à un loyer/)).toBeVisible()
  await expect(page.getByRole('table')).toHaveCount(1)
})
