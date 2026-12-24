import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { openAgent } from './agents'
import { expect, test } from './base'

/**
 * « Le Conseiller budget » asked for the cash-flow of two flats (e2e/server.py,
 * CASHFLOW_SCRIPT): the model is scripted, the sums and the card are real.
 */
const axe = async (page: Page) => {
  const { violations } = await new AxeBuilder({ page }).analyze()
  expect(violations, JSON.stringify(violations, null, 2)).toEqual([])
}

const fits = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)

test('the card says one amount per flat, the rest on demand, and computes again', async ({
  page,
}) => {
  await page.goto('/agents')
  await openAgent(page, 'Le Conseiller budget')
  await page.getByRole('link', { name: 'Discuter avec Le Conseiller budget' }).click()
  await page.getByLabel('Votre message').fill('Quel cash-flow pour ces deux F2 ?')
  await page.getByRole('button', { name: 'Envoyer' }).click()

  const card = page.getByRole('region', { name: 'Cash-flow des deux F2' })
  await expect(card.getByRole('article')).toHaveCount(2)
  // At first sight: a name and an amount each, no form, no table.
  await expect(card.getByRole('table')).toHaveCount(0)
  const flat = card.getByRole('article', { name: 'F2 31 m², La Ciotat' })
  await flat.getByRole('button').click()
  await expect(flat.getByText(/^À vérifier : charges du loyer/)).toBeVisible()
  await expect(flat.getByRole('link', { name: 'Voir l’annonce' })).toBeVisible()

  await flat.getByRole('button', { name: /^Détails/ }).click()
  await expect(flat.getByRole('row')).toHaveCount(5)
  for (const subject of await flat.locator('summary').all()) await subject.click()
  await expect(flat.getByRole('list', { name: 'Hypothèses' })).toBeVisible()
  expect(await fits(page)).toBe(true)
  await axe(page)

  // Another price: computed again by the server, kept after a reload.
  await flat.getByRole('button', { name: /^Modifier/ }).click()
  await flat.getByRole('spinbutton', { name: 'Prix (€)' }).fill('30000')
  await expect(flat.getByText('Calculé avec vos chiffres.')).toBeVisible()
  expect(await fits(page)).toBe(true)
  await axe(page)
  await page.reload()
  await flat.getByRole('button').click()
  await expect(flat.getByText('Calculé avec vos chiffres.')).toBeVisible()
})
