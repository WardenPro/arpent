import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './base'

/**
 * The detail page's « Prix d’offre conseillé », computed by the server from the
 * demo world's nearby sales (arpent/offer.py). demo016 is asked over them,
 * demo011 well under, demo005 has a surface no nearby sale compares with.
 */

const TITLE = 'Prix d’offre conseillé'

test('an ad over the nearby sales gets a range, and works lower it', async ({ page }) => {
  await page.goto('/annonces/demo016')
  const offer = page.getByRole('region', { name: TITLE })
  const answer = offer.getByRole('status')
  await expect(answer).toContainText(/Offre visée[\d\s]+ €/)
  await expect(answer).toContainText(/Première offre[\d\s]+ €/)
  await expect(answer).toContainText(/À ne pas dépasser[\d\s]+ €/)
  await expect(answer).toContainText('au-dessus des ventes proches')
  await expect(answer).toContainText('Estimation, pas une expertise')
  const lines = offer.getByRole('list', { name: 'Détail du calcul' })
  await expect(lines).toContainText('Source : Ventes DVF')
  await expect(offer.getByRole('list', { name: 'Hypothèses du calcul' })).toContainText(
    'Hypothèse, non mesurée',
  )
  const before = await answer.textContent()

  await offer.getByLabel('Travaux à prévoir (€)').fill('30000')
  await expect(lines).toContainText(/−30\s000 €/)
  await expect(answer).toContainText('travaux compris')
  expect(await answer.textContent()).not.toBe(before)

  const axe = await new AxeBuilder({ page }).include('[aria-labelledby="offer-title"]').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('an ad already under the sales gets no lowball', async ({ page }) => {
  await page.goto('/annonces/demo011')
  const answer = page.getByRole('region', { name: TITLE }).getByRole('status')
  await expect(answer).toContainText('le prix affiché')
  await expect(answer).toContainText('Prix affiché déjà bas')
  await expect(answer).not.toContainText('Première offre')
})

test('without comparable sales it says why, and gives no figure', async ({ page }) => {
  await page.goto('/annonces/demo005')
  const offer = page.getByRole('region', { name: TITLE })
  await expect(offer.getByRole('status')).toContainText('Pas de prix conseillé pour ce bien')
  await expect(offer.getByRole('status')).toContainText('Comparaison trop fragile')
  await expect(offer).not.toContainText('Offre visée')
  const axe = await new AxeBuilder({ page }).include('[aria-labelledby="offer-title"]').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('a rental has no offer block', async ({ page }) => {
  await page.goto('/annonces/demo012')
  await expect(page.getByRole('region', { name: 'Budget' })).toBeVisible()
  await expect(page.getByRole('region', { name: TITLE })).toHaveCount(0)
})
