import { expect, test } from '@playwright/test'

/**
 * The location map of an ad's page, in a real browser: the ad, its nearest
 * station and school as pins, and the large map a click opens.
 */

test.beforeEach(async ({ page }) => {
  // The basemap is someone else's server: cut it off, so the run does not
  // depend on it. The pins are DOM nodes, drawn on the plain fallback.
  await page.route(/openfreemap\.org|arcgisonline\.com/, (route) => route.abort())
})

test('an ad’s page maps it with its station and school, and a click opens the map large', async ({
  page,
}) => {
  // The demo world knows no station or school: two of them, placed from the ad itself.
  await page.route('**/api/v1/map/pois*', async (route) => {
    const [west, south, east, north] = new URL(route.request().url()).searchParams
      .get('bbox')!
      .split(',')
      .map(Number) as [number, number, number, number]
    const lat = (south + north) / 2
    const lng = (west + east) / 2
    await route.fulfill({
      json: {
        available: true,
        too_wide: false,
        truncated: false,
        places: [
          { kind: 'station', name: 'Gare du Test', lat: lat + 0.01, lng, levels: [] },
          { kind: 'school', name: 'Jules Ferry', lat, lng: lng + 0.004, levels: ['college'] },
        ],
      },
    })
  })
  await page.goto('/annonces/demo011')
  const location = page.getByRole('region', { name: 'Localisation' })
  await expect(location.getByTitle('Ce bien')).toBeVisible()
  const map = location.getByRole('button', { name: 'Agrandir la carte' })
  const size = await map.boundingBox()
  expect(size?.height).toBeGreaterThanOrEqual(test.info().project.name === 'mobile' ? 280 : 320)
  expect(size?.width).toBeGreaterThanOrEqual(test.info().project.name === 'mobile' ? 280 : 400)
  await expect(location.getByTitle(/^Gare : Gare du Test · /)).toHaveText('Gare')
  await expect(location.getByTitle(/^Jules Ferry \(collège\) · /)).toHaveText('Collège')
  const near = location.getByRole('list', { name: 'Gare et écoles les plus proches' })
  await expect(near.getByRole('listitem')).toHaveCount(2)
  // Nearest first is the map's order: the station, then the school, each with its distance.
  await expect(near.getByRole('listitem').first()).toContainText(/Gare : Gare du Test.*km/)

  // The small map is a still picture: no zoom buttons until it is opened.
  await expect(page.getByRole('button', { name: 'Zoom in' })).toHaveCount(0)
  await location.getByRole('button', { name: 'Agrandir la carte' }).click()
  const dialog = page.getByRole('dialog', { name: /^Localisation · / })
  await expect(dialog.getByTitle('Ce bien')).toBeVisible()
  await expect(dialog.getByTitle(/^Gare : Gare du Test · /)).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Zoom in' })).toBeVisible()
  await dialog.getByRole('button', { name: 'Fermer' }).click()
  await expect(dialog).toHaveCount(0)
  // The page keeps its width with the map in it.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  )
})
