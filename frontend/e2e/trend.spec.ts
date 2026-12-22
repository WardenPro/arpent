import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './base'

/**
 * The detail page's « Tendance du quartier »: the yearly median of the DVF
 * sales around the ad. La Ciotat's sales span five years in the demo world
 * (e2e/demo_world.py), each a little dearer than the last.
 */

test('a sale ad shows how the price around it moved, year by year', async ({ page }) => {
  await page.goto('/annonces/demo011')
  const trend = page.getByRole('figure', { name: 'Tendance du quartier' })
  await expect(trend).toBeVisible()
  await expect(trend).toContainText(/appartements de 47 à 109 m², à moins de 1 km de l’annonce/)
  await expect(trend).toContainText(/\+8 % en 4 ans · de 5\s034 à 5\s430 €\/m² entre 2020 et 2024/)
  await expect(trend.getByRole('img')).toHaveAccessibleName(
    /^Médiane des ventes par année, de 5\s034 €\/m² en 2020 à 5\s430 €\/m² en 2024\. Ce bien : 3\s536 €\/m²\.$/,
  )
  // The same figures as text: a line a year, with the sales it rests on.
  const rows = trend
    .getByRole('table', { name: 'Prix médian et ventes par année' })
    .getByRole('row')
  await expect(rows).toHaveCount(6)
  await expect(rows.nth(1)).toHaveText(/2020\s*5\s034 €\/m²\s*8/)
  await expect(rows.nth(5)).toHaveText(/2024\s*5\s430 €\/m²\s*20/)

  const axe = await new AxeBuilder({ page }).include('figure').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('a rental has no sale-price trend', async ({ page }) => {
  await page.goto('/annonces/demo014')
  await page.getByRole('button', { name: 'Ventes et prix au m²' }).click()
  await expect(page.getByRole('heading', { level: 2, name: 'Marché' })).toBeVisible()
  await expect(page.getByRole('figure', { name: 'Tendance du quartier' })).toHaveCount(0)
})
