import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

/**
 * The La Ciotat capture, end to end: the scripted model (e2e/server.py) calls
 * the real MCP tools over the demo world, and the page streams the answer,
 * the « Annonces à La Ciotat » card and the split view.
 */
test('ask the assistant, get the listings card, open it on the right', async ({ page }) => {
  await page.goto('/chat')
  await expect(page.getByText('Que cherchez-vous ?')).toBeVisible()
  await page.getByLabel('Votre message').fill('Trouve moi des appartements vus mer à la Ciotat')
  await page.getByRole('button', { name: 'Envoyer' }).click()

  await expect(page).toHaveURL(/\/chat\/[a-f0-9]{32}$/)
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
  await expect(page.getByText('2 appels d’outil')).toBeVisible()
  const card = page.getByRole('region', { name: 'Annonces à La Ciotat' })
  await expect(card.getByRole('article')).toHaveCount(1)
  // A stacked deck, the best ad on top: the arrow brings the next one forward.
  await expect(card.getByText('Le meilleur choix')).toBeVisible()
  await card.getByRole('button', { name: 'Annonce suivante' }).click()
  await expect(card.getByText('Annonce 2 sur 3')).toBeAttached()
  await expect(card.getByRole('article')).toHaveCount(1)
  await expect(card.getByRole('link', { name: 'Voir les 6 annonces' })).toHaveAttribute(
    'href',
    /city=La\+Ciotat/,
  )
  // The conversation is listed in the rail and survives a reload.
  const rail = page.getByRole('complementary', { name: 'Navigation principale' })
  if (await rail.isVisible()) {
    // Other projects share the demo account: check the open conversation's entry.
    await expect(rail.locator('a[aria-current="page"]')).toHaveText(/Trouve moi des appartements/)
  }
  await page.reload()
  await expect(page.getByRole('region', { name: 'Annonces à La Ciotat' })).toBeVisible()
  // Stored, the question says when it was sent and the answer how long it took.
  await expect(page.getByText(/^\d{2}:\d{2} · répondu en /)).toBeVisible()
  // « Tout afficher » lays the whole deck out, every ad readable (axe runs on it below).
  const stored = page.getByRole('region', { name: 'Annonces à La Ciotat' })
  await stored.getByRole('button', { name: 'Tout afficher' }).click()
  await expect(stored.getByRole('listitem').getByRole('article')).toHaveCount(3)
  await expect(stored.getByRole('button', { name: 'Empiler' })).toBeVisible()

  await page.getByRole('button', { name: 'Comparer' }).click()
  const right = page.getByRole('complementary', { name: 'Annonces choisies' })
  await expect(right.getByText(/3 annonces choisies par l’assistant/)).toBeVisible()
  await expect(right.getByRole('article')).toHaveCount(3)

  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

/**
 * Windows with its animation effects off tells the browser to reduce motion;
 * the deck still slides, since that is how one sees which way it went.
 */
test('the deck still slides when the system asks for reduced motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/chat')
  await page.getByLabel('Votre message').fill('Trouve moi des appartements vus mer à la Ciotat')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  const card = page.getByRole('region', { name: 'Annonces à La Ciotat' })
  const deck = card.getByRole('group', { name: 'Annonces choisies, la meilleure en premier' })
  await expect(deck.getByRole('article')).toHaveCount(1)

  // Which properties of the deck's own cards start a transition.
  await deck.evaluate((el: HTMLElement) => {
    const slid: string[] = []
    Object.assign(window, { slid })
    el.addEventListener('transitionrun', (e) => {
      if ((e.target as Element).parentElement === el) slid.push(e.propertyName)
    })
  })
  await card.getByRole('button', { name: 'Annonce suivante' }).click()
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { slid: string[] }).slid))
    .toContain('transform')
})

test('a message being typed is kept when the page is left and found again', async ({ page }) => {
  await page.goto('/chat')
  await page.getByLabel('Votre message').fill('Maison à Metz, trois chambres, jardin')
  await page.goto('/documents')
  await page.goto('/chat')
  await expect(page.getByLabel('Votre message')).toHaveValue(
    'Maison à Metz, trois chambres, jardin',
  )
})
