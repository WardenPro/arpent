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
