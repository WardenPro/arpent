import AxeBuilder from '@axe-core/playwright'
import type { Request } from '@playwright/test'
import { expect, test } from './base'

/** Capture 4 on the demo world: prices by commune, ads as bubbles, a way into the explorer. */

test.beforeEach(async ({ page }) => {
  // A blocked worker or a rejected layer only shows up in the console.
  page.on('console', (m) => {
    if (m.type() === 'error' && /Content Security Policy|Worker failed/.test(m.text()))
      throw new Error(m.text())
  })
})

test('describe a place → the map centres on it → a commune → its ads', async ({ page }) => {
  await page.goto('/carte')
  const legend = page.getByRole('region', { name: 'Légende' })
  await expect(legend).toContainText(/zone affichée/i)
  // All of France is wider than the communes: the départements instead.
  await expect(legend).toContainText('Vue par département')
  await expect(page.getByTestId('commune-map')).toHaveAttribute('data-drawn-cells', /^[1-9]\d*$/)

  const box = page.getByRole('textbox', { name: 'Décrire le bien' })
  await box.fill('appartement 3 pièces à Nancy')
  await box.press('Enter')
  // The rail's loading skeletons are statuses too: the map's own message.
  await expect(page.getByRole('status').filter({ hasText: 'Carte centrée' })).toHaveText(
    'Carte centrée sur Nancy.',
  )
  // The bubble first: it comes with the town's own box, once the map has landed.
  // The legend and the cells of France would pass for the town's until then.
  const bubble = page.getByRole('button', { name: /^Nancy : \d+ annonces$/ })
  await expect(bubble).toBeVisible()
  await expect(legend).not.toContainText('Vue par département')
  await expect(legend).toContainText('€/m²')
  await expect(legend.getByRole('listitem').first()).toBeVisible()
  // The choropleth is really on the canvas, not only in the legend.
  await expect(page.getByTestId('commune-map')).toHaveAttribute('data-drawn-cells', /^[1-9]\d*$/)
  await bubble.click()
  const panel = page.getByRole('complementary', { name: 'Commune : Nancy' })
  await expect(panel).toContainText('€/m²')
  await expect(panel).toContainText('tous critères confondus')
  await panel.getByRole('link', { name: 'Voir les annonces filtrées' }).click()
  await expect(page).toHaveURL(/\/annonces\?.*city=Nancy/)
  await expect(page).toHaveURL(/property_type=apartment/)
  await expect(page).toHaveURL(/rooms_min=3/)
  await expect(page.getByRole('article').first()).toContainText('Nancy')
})

test('zoomed out on France, a département shows its ads and leads to its communes', async ({
  page,
}) => {
  await page.goto('/carte')
  const legend = page.getByRole('region', { name: 'Légende' })
  await expect(legend).toContainText('Vue par département')
  // Every département of France outlined; the demo world sells in five of them
  // (its four towns' and Bordeaux's), and has ads in four.
  await expect(legend).toContainText(/ventes · 5 départements · \d+ annonces/)
  await expect(page.getByTestId('commune-map')).toHaveAttribute('data-drawn-cells', /^[1-9]\d*$/)
  // Its ads counted inside each of them.
  const nancy = page.getByRole('button', {
    name: /^Meurthe-et-Moselle \(54\) : \d+ annonces, zoomer dessus$/,
  })
  await expect(nancy).toBeVisible()
  await expect(page.getByRole('button', { name: /zoomer dessus$/ })).toHaveCount(4)

  await nancy.click()
  // Down to the communes: their figures, and the town's own bubble.
  await expect(legend).toContainText(/\d+ communes? ·/)
  await expect(legend).not.toContainText('Vue par département')
  await expect(page.getByRole('button', { name: /^Nancy : \d+ annonces$/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /zoomer dessus$/ })).toHaveCount(0)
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

test('a drag redraws the map before the mouse is released, one box at a time', async ({ page }) => {
  await page.goto('/carte')
  const box = page.getByRole('textbox', { name: 'Décrire le bien' })
  await box.fill('appartement à Nancy')
  await box.press('Enter')
  await expect(page.getByRole('status').filter({ hasText: 'Carte centrée' })).toHaveText(
    'Carte centrée sur Nancy.',
  )
  // The town's box has loaded: its bubble is up, nothing is on its way. The
  // flight there from France takes seconds on a phone without a GPU.
  await expect(page.getByRole('button', { name: /^Nancy : \d+ annonces$/ })).toBeVisible({
    timeout: 15_000,
  })
  const legend = page.getByRole('region', { name: 'Légende' })
  await expect(legend).toHaveAttribute('aria-busy', 'false')

  // The boxes asked while the mouse is down, and how many were on their way at once.
  let held = false
  let asked = 0
  let most = 0
  const loading = new Set<Request>()
  page.on('request', (r) => {
    if (!held || !r.url().includes('/api/v1/map/communes')) return
    asked += 1
    loading.add(r)
    most = Math.max(most, loading.size)
  })
  const done = (r: Request) => loading.delete(r)
  page.on('requestfinished', done)
  page.on('requestfailed', done)
  // Away from the bubble in the middle, the search bar and the legend.
  const area = await page.getByTestId('commune-map').boundingBox()
  if (!area) throw new Error('the map has no box')
  const x = area.x + area.width * 0.7
  const y = area.y + area.height * 0.6
  await page.mouse.move(x, y)
  await page.mouse.down()
  held = true
  const start = Date.now()
  await page.mouse.move(x - 120, y, { steps: 20 })
  // The mouse still down: the box it shows is asked for, and drawn.
  await expect.poll(() => asked).toBeGreaterThan(0)
  await expect(legend).toHaveAttribute('aria-busy', 'false')
  await page.mouse.move(x - 240, y + 40, { steps: 20 })
  await expect.poll(() => asked).toBeGreaterThan(1)
  await expect(legend).toHaveAttribute('aria-busy', 'false')
  const elapsed = Date.now() - start
  held = false
  await page.mouse.up()
  // Never two at once, and a box a quarter of a second at most
  // (LIVE_MS in features/map/liveMove.ts), however slow the machine makes the drag.
  expect(most).toBe(1)
  expect(asked).toBeLessThanOrEqual(elapsed / 250 + 1)
})

test('market and basemap toggles, and the page is accessible', async ({ page }) => {
  await page.goto('/carte')
  await expect(page.getByTestId('commune-map').locator('canvas')).toBeAttached()
  for (const name of ['Location', 'Satellite', '3D', 'Plan', 'Vente']) {
    await page.getByRole('button', { name, exact: true }).click()
    if (name === 'Location') {
      const legend = page.getByRole('region', { name: 'Légende' })
      await expect(legend).toHaveAttribute('aria-busy', 'false')
      await expect(legend).toContainText('Loyers estimés (€/m²/mois)')
      await expect(legend).not.toContainText(/vente/i)
    }
    await expect(page.getByRole('button', { name, exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  }
  const axe = await new AxeBuilder({ page }).exclude('.maplibregl-canvas').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})
