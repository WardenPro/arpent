import { devices, expect, test, type Locator, type Page } from '@playwright/test'

import { STATE } from '../demo'

/**
 * The README's pictures, in the order a visitor reads them. One test, run
 * alone on a fresh demo server (playwright.screenshots.config.ts): the chat it
 * starts is the one the sidebar lists in every later picture.
 */
const OUT = '../docs/images'

/** `top`: scrolled to the top of the view last, once the page has settled. */
async function shoot(page: Page, name: string, top?: Locator) {
  // Every panel loads its own data: wait until none is still on its way.
  await page.waitForLoadState('networkidle')
  await page.evaluate(() => document.fonts.ready)
  await top?.evaluate((el) => el.scrollIntoView({ block: 'start' }))
  await page.screenshot({ path: `${OUT}/${name}.png`, animations: 'disabled' })
}

test('README screenshots', async ({ page, browser }) => {
  test.setTimeout(120_000)

  // The assistant: the La Ciotat question, its tools unfolded, the split view.
  await page.goto('/chat')
  await page
    .getByLabel('Votre message')
    .fill('Trouve-moi des appartements avec vue mer à La Ciotat')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
  await page.getByRole('button', { name: /Ouvrir à droite/ }).click()
  const right = page.getByRole('complementary', { name: 'Annonces choisies' })
  await expect(right.getByRole('article')).toHaveCount(3)
  const chatUrl = page.url()
  // Unfolded last: the conversation is read again once the stream ends.
  await page.waitForLoadState('networkidle')
  await page.getByText('2 appels d’outil').click()
  await expect(page.getByRole('main').getByText('search_cache')).toBeVisible()
  // From the question down: the tools it ran, the answer, the card.
  const question = page.getByRole('main').getByText('Trouve-moi des appartements', { exact: false })
  await shoot(page, 'chat', question.last())

  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Bonjour Camille' })).toBeVisible()
  await expect(page.getByRole('link', { name: /Trouve-moi des appartements/ }).last()).toBeVisible()
  await shoot(page, 'home')

  await page.goto('/annonces?sort=discount')
  await expect(page.getByRole('article')).toHaveCount(20)
  await shoot(page, 'explorer')

  await page.goto('/annonces/demo002')
  await expect(page.getByRole('heading', { name: 'Marché' })).toBeVisible()
  await shoot(page, 'listing', page.getByRole('heading', { name: /^Appartement, 4 pièces/ }))

  // The map, centred on a town of the demo world, its panel open.
  await page.goto('/carte')
  const box = page.getByRole('textbox', { name: 'Décrire le bien' })
  await box.fill('appartement 3 pièces à Nancy')
  await box.press('Enter')
  // With the real basemap (unlike the E2E run, which cuts it off), the style
  // loads from the network before the cells are drawn.
  await expect(page.getByTestId('commune-map')).toHaveAttribute('data-drawn-cells', /^[1-9]\d*$/, {
    timeout: 30_000,
  })
  await page.getByRole('button', { name: /^Nancy : \d+ annonces$/ }).click()
  await expect(page.getByRole('complementary', { name: 'Commune : Nancy' })).toContainText('€/m²')
  // Basemap tiles have no "done" event worth waiting on; give them a moment.
  await page.waitForTimeout(3_000)
  await shoot(page, 'map')

  await page.goto('/agents')
  await expect(page.getByRole('heading', { name: 'Agents', exact: true })).toBeVisible()
  await shoot(page, 'agents')

  // The light theme, on the explorer.
  await page.evaluate(() => localStorage.setItem('arpent.theme', 'light'))
  await page.goto('/annonces?sort=discount')
  await expect(page.getByRole('article')).toHaveCount(20)
  await shoot(page, 'light')
  await page.evaluate(() => localStorage.setItem('arpent.theme', 'dark'))

  // The same conversation on a phone.
  const phone = await browser.newContext({
    ...devices['Pixel 7'],
    deviceScaleFactor: 2,
    storageState: STATE,
  })
  const mobile = await phone.newPage()
  await mobile.goto(chatUrl)
  await expect(mobile.getByText(/6 appartements avec vue mer/)).toBeVisible()
  await mobile.waitForLoadState('networkidle')
  await mobile.evaluate(() => document.fonts.ready)
  await mobile.screenshot({ path: `${OUT}/mobile.png`, animations: 'disabled' })
  await phone.close()
})
