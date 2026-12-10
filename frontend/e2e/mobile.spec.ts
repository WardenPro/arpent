import { expect, test } from '@playwright/test'

/**
 * The phone layout: the folded rail is a single floating button, not a
 * full-height strip, and a conversation never slides sideways — a long link,
 * a wide table or a code block stays inside the column.
 */
test.beforeEach(({ isMobile }) => {
  test.skip(!isMobile, 'phone layout only')
})

test('the folded rail is only its button; the open one is a drawer', async ({ page }) => {
  await page.goto('/')
  const open = page.getByRole('button', { name: 'Déplier la barre latérale' })
  await expect(open).toBeVisible()
  const folded = await open.locator('xpath=..').boundingBox()
  expect(folded?.height).toBeLessThan(48)
  expect(folded?.width).toBeLessThan(48)
  // The page has the whole width.
  const main = await page.getByRole('main').boundingBox()
  expect(main?.x).toBe(0)

  await open.click()
  const rail = page.getByRole('complementary', { name: 'Navigation principale' })
  await rail.getByRole('link', { name: 'Documents' }).click()
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()
  await expect(rail).toBeHidden()

  await open.click()
  await page.getByRole('button', { name: 'Fermer le menu' }).click({ position: { x: 380, y: 400 } })
  await expect(rail).toBeHidden()
})

test('a conversation does not scroll sideways', async ({ page }) => {
  await page.goto('/chat')
  await page.getByLabel('Votre message').fill('Trouve moi des appartements vus mer à la Ciotat')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
  // The answer is done and stored: React no longer redraws it, so what is
  // added below stays.
  await expect(page.getByText(/· répondu en /)).toBeVisible()
  // What real answers carry and the scripted one does not: an ad's URL, a
  // tool's identifier, a five-column table, a long line of code.
  await page
    .locator('.prose-chat')
    .first()
    .evaluate((answer) => {
      answer.insertAdjacentHTML(
        'beforeend',
        '<p><a href="#">https://www.leboncoin.fr/ad/ventes_immobilieres/3321374477</a></p>' +
          '<p><code>borrowing_capacity_with_a_long_identifier</code></p>' +
          '<table><tr><th>Ville</th><th>Prix médian au m²</th><th>Rendement brut</th>' +
          '<th>Taxe foncière</th><th>Mutations DVF</th></tr></table>' +
          '<pre><code>une ligne de code bien plus longue que la largeur d’un téléphone</code></pre>',
      )
    })
  const scroller = page.locator('main [class*="overflow-y-auto"]').first()
  const { scrollWidth, clientWidth } = await scroller.evaluate((el) => ({
    scrollWidth: el.scrollWidth,
    clientWidth: el.clientWidth,
  }))
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth)
  // The link wraps within the column instead of widening it.
  const link = await page.getByRole('link', { name: /ventes_immobilieres/ }).boundingBox()
  expect((link?.x ?? 0) + (link?.width ?? 0)).toBeLessThanOrEqual(clientWidth)
})
