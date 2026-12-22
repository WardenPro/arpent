import { expect, test } from './base'

/**
 * The phone layout: the folded rail is a single floating button, not a
 * full-height strip, the open one is a drawer that scrolls as one page and
 * folds on a swipe to the left, and a conversation never slides sideways — a long link,
 * a wide table or a code block stays inside the column. An ad's photo opens in
 * full screen, where a swipe changes it and two fingers zoom in it.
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

test('on a small phone the drawer scrolls as one page and a swipe to the left folds it', async ({
  page,
}) => {
  // An iPhone SE's screen: the lists and the account band do not both fit.
  await page.setViewportSize({ width: 320, height: 568 })
  await page.goto('/')
  await page.getByRole('button', { name: 'Déplier la barre latérale' }).click()
  const rail = page.getByRole('complementary', { name: 'Navigation principale' })
  await expect(rail).toBeVisible()
  // The drawer itself scrolls, from the header down to the account: no band
  // pinned to the bottom leaving the lists a sliver to scroll in.
  const { scrolls, inner } = await rail.evaluate((el) => ({
    scrolls: el.scrollHeight > el.clientHeight && getComputedStyle(el).overflowY === 'auto',
    inner: [...el.querySelectorAll('*')].filter((c) => getComputedStyle(c).overflowY === 'auto')
      .length,
  }))
  expect(scrolls).toBe(true)
  expect(inner).toBe(0)
  const logout = rail.getByRole('button', { name: 'Se déconnecter' })
  await logout.scrollIntoViewIfNeeded()
  await expect(logout).toBeInViewport()

  // A finger dragged to the left, as a phone sends it.
  const cdp = await page.context().newCDPSession(page)
  const swipe = async (from: number, to: number) => {
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchStart',
      touchPoints: [{ x: from, y: 300 }],
    })
    for (let i = 1; i <= 8; i++) {
      await cdp.send('Input.dispatchTouchEvent', {
        type: 'touchMove',
        touchPoints: [{ x: from + ((to - from) * i) / 8, y: 302 }],
      })
    }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  }
  await swipe(200, 170) // too short: the drawer springs back
  await expect(rail).toBeVisible()
  await swipe(220, 40)
  await expect(rail).toBeHidden()
})

test('no page scrolls sideways, even with long titles', async ({ page }) => {
  // Titles as people type them: one long line, no break a phone could use.
  const title =
    'Cherche moi un immeuble avec 4 appartements loyer minimum 600 euros par lot à Nancy'
  const now = Math.floor(Date.now() / 1000)
  await page.route('**/api/v1/chats', (route) =>
    route.request().method() === 'GET'
      ? route.fulfill({
          json: [1, 2, 3].map((i) => ({
            id: `long${i}`,
            title: `${title} ${i}`,
            updated_at: now,
            pending: false,
          })),
        })
      : route.continue(),
  )
  const pages = [
    '/',
    '/annonces',
    '/annonces/demo011',
    '/agents',
    '/documents',
    '/notifications',
    '/tarifs',
    '/compte',
    '/admin',
  ]
  // The phone the project emulates, then an iPhone SE, the narrowest still sold.
  const phone = page.viewportSize()!
  for (const width of [phone.width, 320]) {
    await page.setViewportSize({ width, height: phone.height })
    for (const path of pages) {
      await page.goto(path)
      await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible()
      // What loads after the heading (the admin's accounts, a listing's
      // sales nearby) is what widens a page.
      await page.waitForLoadState('networkidle')
      // The column, and the page itself: a positioned element can escape the
      // column and widen the whole document.
      const widths = await page
        .getByRole('main')
        .evaluate((main) =>
          [main, document.documentElement].map((el) => el.scrollWidth - el.clientWidth),
        )
      expect(widths, `${path} scrolls sideways at ${width}px`).toEqual([0, 0])
    }
  }
  await page.setViewportSize(phone)
  // The long title is cut with « … » inside its card, not laid out in full.
  await page.goto('/')
  const row = page.getByRole('link', { name: new RegExp(`${title} 1`) })
  const box = await row.boundingBox()
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(page.viewportSize()!.width)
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

test('an ad’s photo opens in full screen: a swipe changes it, two fingers zoom', async ({
  page,
}) => {
  await page.goto('/annonces/demo011')
  await page.getByRole('button', { name: 'Agrandir la photo' }).tap()
  const viewer = page.getByRole('dialog', { name: 'Photos en plein écran' })
  await expect(viewer.getByText(/^1 \/ \d+$/)).toBeVisible()
  const photo = viewer.getByRole('img', { name: /^Photo \d+ sur \d+$/ })
  await expect
    .poll(() => photo.evaluate((img: HTMLImageElement) => img.naturalWidth))
    .toBeGreaterThan(0)
  const close = await viewer.getByRole('button', { name: 'Fermer' }).boundingBox()
  expect(close?.width).toBeGreaterThanOrEqual(44)
  expect(close?.height).toBeGreaterThanOrEqual(44)

  // Fingers as a phone sends them: each goes from its first place to its second.
  const cdp = await page.context().newCDPSession(page)
  const drag = async (...fingers: { from: number; to: number }[]) => {
    const at = (part: number) =>
      fingers.map(({ from, to }, id) => ({ id, x: from + (to - from) * part, y: 300 }))
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: at(0) })
    for (let i = 1; i <= 8; i++) {
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: at(i / 8) })
    }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  }
  await drag({ from: 300, to: 120 })
  await expect(viewer.getByText(/^2 \/ \d+$/)).toBeVisible()

  const before = (await photo.boundingBox())!
  await drag({ from: 180, to: 100 }, { from: 220, to: 300 })
  await expect
    .poll(async () => (await photo.boundingBox())!.width)
    .toBeGreaterThan(before.width * 2)
  // The photo grew, not the page.
  expect(await page.evaluate(() => window.visualViewport!.scale)).toBe(1)

  await viewer.getByRole('button', { name: 'Fermer' }).tap()
  await expect(viewer).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Photo 2 sur/ })).toHaveAttribute(
    'aria-current',
    'true',
  )
})
