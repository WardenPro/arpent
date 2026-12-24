import AxeBuilder from '@axe-core/playwright'
import { openAgent } from './agents'
import { expect, test } from './base'

/**
 * A request too vague to search (« Cherche-moi un appartement »): the
 * scripted « Chasseur d'affaires » (e2e/server.py, SEARCH_FORM_SCRIPT) shows
 * the search form, the person fills it in, and their answer starts the search.
 */
test('a vague request gets a search form; filled in, it starts the search', async ({ page }) => {
  await page.goto('/agents')
  await openAgent(page, "Le Chasseur d'affaires")
  await page.getByRole('link', { name: "Discuter avec Le Chasseur d'affaires" }).click()
  await page.getByLabel('Votre message').fill('Cherche-moi un appartement')
  await page.getByRole('button', { name: 'Envoyer' }).click()

  const card = page.getByRole('group', { name: "Votre recherche d'appartement" })
  await expect(card).toBeVisible()
  await expect(page.getByText(/il me manque la zone et le budget/)).toBeVisible()
  // What the request said is already chosen.
  await expect(card.getByRole('radio', { name: 'Appartement' })).toBeChecked()
  const axe = await new AxeBuilder({ page })
    .include('[role=group][aria-label^="Votre recherche"]')
    .analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])

  await card.getByText('Achat', { exact: true }).click()
  await card.getByLabel('Commune ou zone').fill('La Ciotat')
  await card.getByLabel('Rayon').selectOption('10')
  await card.getByLabel('Budget max (€)').fill('250 000')
  await card.getByLabel('Pièces min').fill('2')
  await card.getByRole('button', { name: 'Lancer la recherche' }).click()

  // The answer is the person's message, in words, and the search follows.
  await expect(
    page.getByText(/^Achat · appartement · La Ciotat \(10 km\) · 250\s000\s€ max · 2 pièces min$/),
  ).toBeVisible()
  await expect(page.getByRole('group', { name: 'Appartements à La Ciotat' })).toBeVisible()
  await expect(card.getByRole('status')).toHaveText('Recherche envoyée')
  await expect(card.getByLabel('Commune ou zone')).toBeDisabled()

  // Reloaded, the card still shows what was sent, and cannot be sent again.
  await page.reload()
  const stored = page.getByRole('group', { name: "Votre recherche d'appartement" })
  await expect(stored.getByRole('radio', { name: 'Achat' })).toBeChecked()
  await expect(stored.getByRole('radio', { name: 'Appartement' })).toBeChecked()
  await expect(stored.getByLabel('Commune ou zone')).toHaveValue('La Ciotat')
  await expect(stored.getByLabel('Rayon')).toHaveValue('10')
  await expect(stored.getByLabel('Budget max (€)')).toHaveValue(/250\s?000/)
  await expect(stored.getByLabel('Pièces min')).toHaveValue('2')
  await expect(stored.getByLabel('Commune ou zone')).toBeDisabled()
  await expect(stored.getByRole('button', { name: 'Lancer la recherche' })).toHaveCount(0)
})
