import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

/**
 * The detail page's « Budget »: what the ad costs to finance, computed by the
 * server with the assistant's own rules (tools/borrowing.py), over the demo
 * world. demo011 is on sale, demo012 for rent.
 */

test('a sale gives its monthly payment, and the settings recompute it', async ({ page }) => {
  await page.goto('/annonces/demo011')
  const budget = page.getByRole('region', { name: 'Budget' })
  const answer = budget.getByRole('status')
  // The server's defaults: a tenth of the price, 25 years, the indicative rate.
  await expect(answer).toContainText(/Mensualité estimée[\d\s]+ €\/mois/)
  await expect(answer).toContainText('sur 25 ans à 3,45 %')
  const notes = budget.getByRole('list', { name: 'Hypothèses du calcul' })
  await expect(notes).toContainText('par défaut, 10 % du prix')
  await expect(notes).toContainText('taux indicatif')
  await expect(notes).toContainText('Frais de notaire 7,5 % du prix (ancien)')
  await expect(notes).toContainText('Estimation, pas une offre de prêt.')
  const before = await answer.textContent()

  // By the keyboard alone: the fields follow one another.
  await budget.getByLabel('Apport (€)').focus()
  await page.keyboard.type('0')
  await page.keyboard.press('Tab')
  await expect(budget.getByLabel('Durée')).toBeFocused()
  await budget.getByLabel('Durée').selectOption('15')
  await budget.getByLabel('Taux (% par an)').fill('3')
  await expect(answer).toContainText('sur 15 ans à 3 %')
  expect(await answer.textContent()).not.toBe(before)
  await expect(notes).toContainText('Apport de 0 €.')
  // No down payment at all: the server's own warning.
  await expect(budget.getByRole('list', { name: 'À savoir sur ce prêt' })).toContainText(
    'apport ne couvre pas les frais',
  )

  await budget.getByLabel('Logement neuf (frais de notaire réduits)').check()
  await expect(notes).toContainText('Frais de notaire 2,5 % du prix (neuf)')

  const axe = await new AxeBuilder({ page }).include('[aria-labelledby="budget-title"]').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])

  // The settings are the reader's: they are there again on the next visit.
  await page.reload()
  await expect(budget.getByRole('status')).toContainText('sur 15 ans à 3 %')
  await expect(budget.getByLabel('Apport (€)')).toHaveValue('0')
  await expect(budget.getByLabel('Logement neuf (frais de notaire réduits)')).not.toBeChecked()
})

test('a field out of range says why and keeps the last figures', async ({ page }) => {
  await page.goto('/annonces/demo011')
  const budget = page.getByRole('region', { name: 'Budget' })
  await expect(budget.getByRole('status')).toContainText('sur 25 ans')
  const rate = budget.getByLabel('Taux (% par an)')
  await rate.fill('40')
  await expect(rate).toHaveAttribute('aria-invalid', 'true')
  await expect(budget.getByText('Taux : entre 0 et 15 % par an.')).toBeVisible()
  await expect(budget.getByRole('status')).toContainText('à 3,45 %')
  const axe = await new AxeBuilder({ page }).include('[aria-labelledby="budget-title"]').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('a rental gives the income its rent asks for', async ({ page }) => {
  await page.goto('/annonces/demo012')
  const budget = page.getByRole('region', { name: 'Budget' })
  await expect(budget.getByRole('status')).toContainText(
    /Revenu net nécessaire[\d\s]+ €\/mois3 fois le loyer de [\d\s]+ €/,
  )
  await expect(budget.getByRole('list', { name: 'Hypothèses du calcul' })).toContainText(
    'au moins 3 fois le loyer charges comprises',
  )
  await expect(budget.getByRole('form')).toHaveCount(0)
})
