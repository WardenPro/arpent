import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { openAgent } from './agents'
import { expect, test } from './base'

/**
 * The light theme's colours against axe (WCAG AA, 4.5:1 for text). The other
 * specs run axe in the default, dark theme: without these, a colour that only
 * fails on white goes unseen.
 */
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('arpent.theme', 'light'))
})

async function accessible(page: Page, part?: string) {
  await expect(page.locator('html')).toHaveClass(/\blight\b/)
  const axe = new AxeBuilder({ page }).exclude('.maplibregl-canvas')
  if (part) axe.include(part)
  const { violations } = await axe.analyze()
  expect(violations, JSON.stringify(violations, null, 2)).toEqual([])
}

test('light theme: the green pills of the explorer cards', async ({ page }) => {
  await page.goto('/annonces?city=Nancy&kind=for_sale')
  await expect(page.getByText('Nouvelle annonce').first()).toBeVisible()
  await expect(page.getByText(/Opportunité, \d+ % sous le marché/).first()).toBeVisible()
  await accessible(page)
})

test('light theme: the pressed buttons of the map view', async ({ page }) => {
  await page.goto('/annonces?city=Nancy&kind=for_sale&vue=carte')
  await expect(page.getByTestId('results-map')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Vente' })).toHaveAttribute('aria-pressed', 'true')
  await accessible(page)
})

test('light theme: the ad page', async ({ page }) => {
  await page.goto('/annonces/demo011')
  await expect(page.getByRole('heading', { name: 'Marché' })).toBeVisible()
  await expect(page.getByText('Rien de recensé').first()).toBeVisible()
  await accessible(page)
})

test('light theme: the deck of ads in an answer', async ({ page }) => {
  await page.goto('/chat')
  await page.getByLabel('Votre message').fill('Trouve moi des appartements vus mer à la Ciotat')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
  const card = page.getByRole('group', { name: 'Annonces à La Ciotat' })
  await expect(card.getByText('Le meilleur choix')).toBeVisible()
  await accessible(page)
})

test('light theme: a chosen answer in the search form', async ({ page }) => {
  await page.goto('/agents')
  await openAgent(page, "Le Chasseur d'affaires")
  await page.getByRole('link', { name: "Discuter avec Le Chasseur d'affaires" }).click()
  await page.getByLabel('Votre message').fill('Cherche-moi un appartement')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  const card = page.getByRole('group', { name: "Votre recherche d'appartement" })
  await expect(card.getByRole('radio', { name: 'Appartement' })).toBeChecked()
  await expect(page.getByText(/il me manque la zone et le budget/)).toBeVisible()
  await accessible(page, '[role=group][aria-label^="Votre recherche"]')
})
