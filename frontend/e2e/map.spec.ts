import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

/** Capture 4 on the demo world: prices by commune, ads as bubbles, a way into the explorer. */

test.beforeEach(async ({ page }) => {
  // A blocked worker or a rejected layer only shows up in the console.
  page.on('console', (m) => {
    if (m.type() === 'error' && /Content Security Policy|Worker failed/.test(m.text()))
      throw new Error(m.text())
  })
  // The basemap is someone else's server: cut it off, so the run does not
  // depend on it and the blank-style fallback is exercised every time.
  await page.route(/openfreemap\.org|arcgisonline\.com/, (route) => route.abort())
})

test('describe a place → the map centres on it → a commune → its ads', async ({ page }) => {
  await page.goto('/carte')
  const legend = page.getByRole('region', { name: 'Légende' })
  await expect(legend).toContainText(/zone affichée/i)
  // All of France is wider than the choropleth draws.
  await expect(legend).toContainText('Zoomez sur une région')

  const box = page.getByRole('textbox', { name: 'Décrire le bien' })
  await box.fill('appartement 3 pièces à Nancy')
  await box.press('Enter')
  // The rail's loading skeletons are statuses too: the map's own message.
  await expect(page.getByRole('status').filter({ hasText: 'Carte centrée' })).toHaveText(
    'Carte centrée sur Nancy.',
  )
  await expect(legend).toContainText('€/m²')
  await expect(legend.getByRole('listitem').first()).toBeVisible()
  // The choropleth is really on the canvas, not only in the legend.
  await expect(page.getByTestId('commune-map')).toHaveAttribute('data-drawn-cells', /^[1-9]\d*$/)

  const bubble = page.getByRole('button', { name: /^Nancy : \d+ annonces$/ })
  await expect(bubble).toBeVisible()
  await bubble.click()
  const panel = page.getByRole('complementary', { name: 'Commune : Nancy' })
  await expect(panel).toContainText('€/m²')
  await panel.getByRole('link', { name: /Voir les \d+ annonces/ }).click()
  await expect(page).toHaveURL(/\/annonces\?.*city=Nancy/)
  await expect(page).toHaveURL(/property_type=apartment/)
  await expect(page.getByRole('article').first()).toContainText('Nancy')
})

test('market and basemap toggles, and the page is accessible', async ({ page }) => {
  await page.goto('/carte')
  await expect(page.getByTestId('commune-map').locator('canvas')).toBeAttached()
  for (const name of ['Location', 'Satellite', '3D', 'Plan', 'Vente']) {
    await page.getByRole('button', { name, exact: true }).click()
    await expect(page.getByRole('button', { name, exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  }
  const axe = await new AxeBuilder({ page }).exclude('.maplibregl-canvas').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})
