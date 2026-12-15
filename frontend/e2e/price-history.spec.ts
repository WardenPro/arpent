import { expect, test } from '@playwright/test'

/**
 * The detail page's « Historique du prix », over the demo world's price
 * levels (e2e/demo_world.py): two drops for demo011, one level for the others.
 */

test('an ad whose price dropped shows its history, in a curve and in figures', async ({ page }) => {
  await page.goto('/annonces/demo011')
  const block = page.locator('section', {
    has: page.getByRole('heading', { name: 'Historique du prix' }),
  })
  await expect(block).toContainText('2 baisses en 91 jours')
  await expect(block).toContainText(/−\d,\d % depuis la première observation/)
  await expect(block.getByRole('img', { name: /^Courbe du prix : / })).toBeVisible()
  await expect(block.getByRole('listitem')).toHaveCount(3)
})

test('an ad whose price never moved says so in one line, without a curve', async ({ page }) => {
  await page.goto('/annonces/demo003')
  const block = page.locator('section', {
    has: page.getByRole('heading', { name: 'Historique du prix' }),
  })
  await expect(block).toContainText('Prix inchangé depuis la première observation')
  await expect(block.getByRole('img')).toHaveCount(0)
})
