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

test('zoomed in on a town, its ads stay on the map, one pin each, and open', async ({ page }) => {
  await page.goto('/carte')
  const box = page.getByRole('textbox', { name: 'Décrire le bien' })
  await box.fill('appartement à Nancy')
  await box.press('Enter')
  await expect(page.getByRole('status').filter({ hasText: 'Carte centrée' })).toHaveText(
    'Carte centrée sur Nancy.',
  )
  // The town's view (zoom 13): one bubble for its ads.
  const map = page.getByTestId('commune-map')
  await expect(page.getByRole('button', { name: /^Nancy : \d+ annonces$/ })).toBeVisible()

  // One step closer: the street. The ads themselves replace the bubble.
  await page.getByRole('button', { name: 'Zoom in' }).click()
  const pins = map.getByRole('link', { name: / — [\d\s]+ €$/ })
  await expect(pins.first()).toBeVisible()
  await expect(page.getByRole('button', { name: /^Nancy : \d+ annonces$/ })).toHaveCount(0)
  const legend = page.getByRole('region', { name: 'Légende' })
  await expect(legend).toContainText(/\d+ annonces? sur la carte/)
  const said = Number((await legend.textContent())?.match(/(\d+) annonces? sur la carte/)?.[1])
  await expect(pins).toHaveCount(said)
  // The demo's Nancy has twelve sales, all within a few hundred metres.
  expect(said).toBe(12)
  // The prices are still drawn under the pins, repainted for the new box.
  await expect(map).toHaveAttribute('data-drawn-cells', /^[1-9]\d*$/)

  await pins.first().click()
  await expect(page).toHaveURL(/\/annonces\/demo\d{3}$/)
})

test('a drag redraws the map before the mouse is released, a few boxes at most', async ({
  page,
}) => {
  await page.goto('/carte')
  const box = page.getByRole('textbox', { name: 'Décrire le bien' })
  await box.fill('appartement à Nancy')
  await box.press('Enter')
  // The town's box has loaded: its bubble is up, nothing is on its way.
  await expect(page.getByRole('button', { name: /^Nancy : \d+ annonces$/ })).toBeVisible()
  const legend = page.getByRole('region', { name: 'Légende' })
  await expect(legend).toHaveAttribute('aria-busy', 'false')

  let held = false
  const asked: string[] = []
  page.on('request', (r) => {
    if (held && r.url().includes('/api/v1/map/communes')) asked.push(r.url())
  })
  // Away from the bubble in the middle, the search bar and the legend.
  const area = await page.getByTestId('commune-map').boundingBox()
  if (!area) throw new Error('the map has no box')
  const x = area.x + area.width * 0.7
  const y = area.y + area.height * 0.6
  await page.mouse.move(x, y)
  await page.mouse.down()
  held = true
  await page.mouse.move(x - 120, y, { steps: 20 })
  // The mouse still down: the box it shows is asked for, and drawn.
  await expect.poll(() => asked.length).toBeGreaterThan(0)
  await expect(legend).toHaveAttribute('aria-busy', 'false')
  await page.mouse.move(x - 240, y + 40, { steps: 20 })
  await expect.poll(() => asked.length).toBeGreaterThan(1)
  await expect(legend).toHaveAttribute('aria-busy', 'false')
  // Forty mouse moves, a box every quarter second at most.
  expect(asked.length).toBeLessThan(10)
  held = false
  await page.mouse.up()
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
