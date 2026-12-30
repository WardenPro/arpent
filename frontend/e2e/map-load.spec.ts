import type { Page, Route } from '@playwright/test'
import { expect, test } from './base'

/**
 * The maps' code is fetched on demand (MapLibre's stylesheet with it). That
 * fetch can fail: a link down for a moment, a new version deployed while the
 * tab is open. The page says so and goes on, with nothing left uncaught.
 */

const STYLE = '**/assets/maplibre-*.css'
const FAILED = 'La carte n’a pas pu se charger.'

const gone = (route: Route) => route.fulfill({ status: 404 })

function uncaughtOn(page: Page): string[] {
  const uncaught: string[] = []
  page.on('pageerror', (error) => uncaught.push(error.message))
  return uncaught
}

const reload = (page: Page) => page.getByRole('button', { name: 'Recharger la page' })

const SCREENS: [screen: string, url: string, chunk: string][] = [
  ['the price map', '/carte', STYLE],
  ['the price map, its own code gone', '/carte', '**/assets/CommuneMap-*.js'],
  ['the explorer’s map', '/annonces?city=Nancy&vue=carte', STYLE],
  ['the map of an ad', '/annonces/demo000', STYLE],
]

for (const [screen, url, chunk] of SCREENS) {
  test(`${screen}: what could not load says so, and a reload brings it`, async ({ page }) => {
    const uncaught = uncaughtOn(page)
    await page.route(chunk, gone)
    await page.goto(url)
    await expect(page.getByText(FAILED)).toBeVisible()
    await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)
    expect(uncaught).toEqual([])

    await page.unroute(chunk)
    await reload(page).click()
    await expect(page.locator('.maplibregl-canvas').first()).toBeVisible()
    await expect(page.getByText(FAILED)).toHaveCount(0)
    expect(uncaught).toEqual([])
  })
}

test('left while the map was loading: nothing uncaught, then or on the way back', async ({
  page,
}) => {
  const uncaught = uncaughtOn(page)
  let held: (route: Route) => void
  const asked = new Promise<Route>((resolve) => (held = resolve))
  await page.route(STYLE, (route) => held(route))

  await page.goto('/carte')
  const route = await asked
  // Within the app: a full load would drop the request with the document.
  await page.evaluate(() => {
    history.pushState(null, '', '/favoris')
    dispatchEvent(new PopStateEvent('popstate'))
  })
  await expect(page.getByRole('heading', { level: 1, name: 'Favoris' })).toBeVisible()
  const failed = page.waitForEvent('requestfailed')
  await route.abort()
  await failed

  await page.goBack()
  await expect(page.getByText(FAILED)).toBeVisible()
  expect(uncaught).toEqual([])
})
