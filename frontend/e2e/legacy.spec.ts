import type { Locator, Page } from '@playwright/test'
import { expect, test } from './base'

/**
 * The legacy map (arpent/web/static) takes MapLibre from unpkg. When it does
 * not come (network filter, CDN down), the page says so and goes on.
 */
test('the legacy map without its library says so, with nothing left uncaught', async ({ page }) => {
  const uncaught: string[] = []
  page.on('pageerror', (error) => uncaught.push(error.message))
  let asked = 0
  await page.route('https://unpkg.com/**', (route) => {
    if (route.request().url().endsWith('.js')) asked += 1
    return route.abort()
  })
  await page.goto('/legacy')

  const notice = page.getByRole('alert')
  await expect(notice).toContainText('La carte n’a pas pu se charger.')
  await expect(page.getByRole('textbox', { name: 'Rechercher une commune' })).toBeHidden()

  // What does not need a map still answers.
  const title = page.locator('#ptitle')
  await page.getByRole('button', { name: 'Filtres' }).click()
  await expect(title).toHaveText('Filtres')
  await page.getByRole('button', { name: 'Location' }).click()
  await page.getByRole('button', { name: 'Couches' }).click()
  await page.getByRole('button', { name: 'Satellite' }).click()
  const theme = await page.locator('html').getAttribute('data-theme')
  await page.getByRole('button', { name: 'Basculer entre thème clair et sombre' }).click()
  await expect(page.locator('html')).not.toHaveAttribute('data-theme', theme!)
  await page.getByRole('button', { name: 'Liste' }).click()
  await expect(page.locator('#lbody')).toContainText('Pas de carte, pas d’annonces à lister.')
  expect(uncaught).toEqual([])

  expect(asked).toBe(1)
  await notice.getByRole('button', { name: 'Recharger la page' }).click()
  await expect.poll(() => asked).toBe(2)
  await expect(notice).toBeVisible()
  expect(uncaught).toEqual([])
})

/** A MapLibre that draws nothing: the page as it is once the library has come. */
const STUB = `window.maplibregl = {
  Map: class { on() {} once() {} addControl() {} setStyle() {} getLayer() {} },
  NavigationControl: class {},
  ScaleControl: class {},
}`

async function open(page: Page, map: 'present' | 'absent') {
  await page.route('https://unpkg.com/**', (route) =>
    map === 'present' && route.request().url().endsWith('.js')
      ? route.fulfill({ contentType: 'application/javascript', body: STUB })
      : route.abort(),
  )
  // The page pins the real library's hash, which the stand-in cannot match.
  await page.route('**/legacy', async (route) => {
    const response = await route.fetch()
    const html = (await response.text()).replace(/ integrity="[^"]*" crossorigin="anonymous"/g, '')
    await route.fulfill({ response, body: html })
  })
  await page.goto('/legacy')
  await expect(page.locator('#ptitle')).toHaveText('Couches')
}

/** Nothing lies over it: the element at its centre is itself (or inside it). */
async function uncovered(target: Locator) {
  await expect
    .poll(() =>
      target.evaluate((el) => {
        const box = el.getBoundingClientRect()
        const top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)
        return el.contains(top) ? 'itself' : (top?.closest('[id]')?.id ?? 'off screen')
      }),
    )
    .toBe('itself')
}

async function reachableClose(panel: Locator) {
  const close = panel.locator('.x')
  await uncovered(panel.locator('h2'))
  await uncovered(close)
  const box = (await close.boundingBox())!
  expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(24)
}

for (const map of ['present', 'absent'] as const) {
  for (const [phone, size] of [
    ['a large phone', null],
    ['a small phone', { width: 320, height: 568 }],
  ] as const) {
    test(`map ${map}, ${phone}: every panel can be read and closed`, async ({ page, isMobile }) => {
      test.skip(!isMobile, 'the phone layout')
      if (size) await page.setViewportSize(size)
      await open(page, map)
      const layers = page.locator('#layers')
      for (const tab of ['Cockpit', 'Couches', 'Filtres', 'Zones']) {
        await page.locator('#bar').getByRole('button', { name: tab }).click()
        await expect(layers.locator('h2')).toHaveText(tab)
        await reachableClose(layers)
      }
      // The longest thing the foot says leaves the tabs free.
      await page.evaluate(() => {
        document.getElementById('foot')!.textContent = 'fond de carte injoignable (fond de carte)'
      })
      const bar = (await page.locator('#bar').boundingBox())!
      const foot = await page.locator('#foot').boundingBox() // none without a map
      if (foot) expect(foot.y + foot.height).toBeLessThanOrEqual(bar.y)
      // The top controls do not lie on one another either.
      for (const button of await page.locator('#modes button').all()) await uncovered(button)
      if (map === 'present') await uncovered(page.locator('#q'))
      await layers.locator('.x').click()
      await expect(layers).toBeHidden()

      await page.locator('#views').getByRole('button', { name: 'Liste' }).click()
      const list = page.locator('#list')
      await reachableClose(list)
      // All of it on screen, not hanging off the left edge.
      expect((await list.boundingBox())!.x).toBeGreaterThanOrEqual(0)
      await list.locator('.x').click()
      await expect(list).toBeHidden()
    })
  }
}

test('on a desktop the controls stay where they were', async ({ page, isMobile }) => {
  test.skip(isMobile, 'the desktop layout')
  await open(page, 'present')
  const at = async (id: string) => (await page.locator(id).boundingBox())!
  expect(await at('#layers')).toMatchObject({ x: 14, y: 14, width: 276 })
  expect((await at('#find')).y).toBe(14)
  expect((await at('#modes')).y).toBe(14)
})
