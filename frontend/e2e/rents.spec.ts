import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './base'

/**
 * The market of an ad opens on its own prices: rents for a rental (demo012),
 * sales and their €/m² for a sale (demo011).
 */

test('a rental opens on the rents around it, the sales a click away', async ({ page }) => {
  await page.goto('/annonces/demo012')
  const rents = page.getByRole('region', { name: 'Loyers aux alentours' })
  await expect(rents).toContainText('loyer médian')
  await expect(rents.getByRole('table', { name: /^Loyers de biens comparables/ })).toContainText(
    'Département 13',
  )
  await expect(rents).not.toContainText('€/m²')
  await expect(page.getByRole('heading', { level: 2, name: 'Marché' })).toHaveCount(0)
  const axe = await new AxeBuilder({ page }).include('[aria-labelledby="rents-title"]').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])

  const views = page.getByRole('group', { name: 'Prix affichés' })
  await views.getByRole('button', { name: 'Ventes et prix au m²' }).click()
  await expect(page.getByRole('table', { name: 'Ventes comparables à proximité' })).toBeVisible()
  await expect(rents).toHaveCount(0)
  await views.getByRole('button', { name: 'Loyers' }).click()
  await expect(rents).toBeVisible()
})

test('a sale opens on the sales, with no rents to switch to', async ({ page }) => {
  await page.goto('/annonces/demo011')
  await expect(page.getByRole('table', { name: 'Ventes comparables à proximité' })).toBeVisible()
  await expect(page.getByRole('group', { name: 'Prix affichés' })).toHaveCount(0)
})
