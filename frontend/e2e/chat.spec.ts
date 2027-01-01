import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './base'
import { openAgent } from './agents'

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
  const card = page.getByRole('group', { name: 'Annonces à La Ciotat' })
  await expect(card.getByRole('article')).toHaveCount(1)
  // The composer has its own row and never covers the bottom of the deck.
  await card.evaluate((el) => el.scrollIntoView({ block: 'end' }))
  const composer = page.getByLabel('Votre message').locator('xpath=ancestor::form')
  await expect
    .poll(async () => {
      const deck = await card.boundingBox()
      const input = await composer.boundingBox()
      return deck && input && deck.y + deck.height <= input.y + 1
    })
    .toBe(true)
  // A stacked deck, the best ad on top: the arrow brings the next one forward.
  await expect(card.getByText('Le meilleur choix')).toBeVisible()
  await card.getByRole('button', { name: 'Annonce suivante' }).click()
  await expect(card.getByText('Annonce 2 sur 3')).toBeAttached()
  await expect(card.getByRole('article')).toHaveCount(1)
  await expect(card.getByRole('link', { name: 'Voir tous les résultats' })).toHaveAttribute(
    'href',
    /city=La\+Ciotat/,
  )
  // On a wide screen the picks open on the right as they arrive, the rail folded to icons.
  if (!test.info().project.name.includes('mobile')) {
    const split = page.getByRole('complementary', { name: 'Annonces choisies' })
    await expect(split.getByText('3 annonces choisies par l’assistant')).toBeVisible()
    await expect(card.getByRole('button', { name: 'Ouvert à droite' })).toBeVisible()
    await expect(page.getByRole('complementary', { name: 'Raccourcis' })).toBeVisible()
    await split.getByRole('button', { name: 'Voir toutes les annonces' }).click()
    await expect(split.getByText('6 biens')).toBeVisible()
    await expect(split.getByRole('article')).toHaveCount(6)
    await page.getByRole('button', { name: 'Déplier la barre latérale' }).click()
  }
  // The conversation is listed in the rail and survives a reload.
  const rail = page.getByRole('complementary', { name: 'Navigation principale' })
  if (await rail.isVisible()) {
    // Other projects share the demo account: check the open conversation's entry.
    await expect(rail.locator('a[aria-current="page"]')).toHaveText(/Trouve moi des appartements/)
  }
  await page.reload()
  await expect(page.getByRole('group', { name: 'Annonces à La Ciotat' })).toBeVisible()
  // Stored, the question says when it was sent and the answer how long it took.
  // With its day once midnight has passed since (`formatMessageTime`).
  await expect(page.getByText(/^(\d{1,2} \S+( \d{4})?, )?\d{2}:\d{2} · répondu en /)).toBeVisible()
  // « Tout afficher » lays the whole deck out, every ad readable (axe runs on it below).
  const stored = page.getByRole('group', { name: 'Annonces à La Ciotat' })
  await stored.getByRole('button', { name: 'Tout afficher' }).click()
  await expect(stored.getByRole('listitem').getByRole('article')).toHaveCount(3)
  await expect(stored.getByRole('button', { name: 'Empiler' })).toBeVisible()

  await page.getByRole('button', { name: 'Ouvrir à droite' }).click()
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
  const card = page.getByRole('group', { name: 'Annonces à La Ciotat' })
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
    .toContain('translate')
})

/** The deck in « focus fixe »: the active ad and its frame never move, the others scroll around them. */
test('the active ad keeps its place while the deck scrolls around it', async ({ page }, info) => {
  await page.goto('/chat')
  await page.getByLabel('Votre message').fill('Trouve moi des appartements vus mer à la Ciotat')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  const card = page.getByRole('group', { name: 'Annonces à La Ciotat' })
  const deck = card.getByRole('group', { name: /la meilleure en premier/ })
  const frame = card.getByTestId('deck-frame')
  const active = card.getByRole('article')
  await expect(card.getByText('Annonce 1 sur 3')).toBeAttached()
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
  await deck.scrollIntoViewIfNeeded()
  // Within the block: the chat may scroll on its own to stay at the bottom.
  const where = async (el: typeof frame) => {
    const [box, block] = await Promise.all([el.boundingBox(), card.boundingBox()])
    if (!box || !block) return null
    return { x: box.x - block.x, y: box.y - block.y, width: box.width, height: box.height }
  }
  const place = { frame: await where(frame), card: await where(active) }
  expect(place.card).not.toBeNull()

  await card.getByRole('button', { name: 'Annonce suivante' }).click()
  await expect(card.getByText('Annonce 2 sur 3')).toBeAttached()
  await expect.poll(() => where(active)).toEqual(place.card)
  expect(await where(frame)).toEqual(place.frame)

  if (info.project.name !== 'desktop') return
  // A notch of the wheel over the deck: one ad, and the chat does not scroll.
  const scrolled = () =>
    deck.evaluate((el: HTMLElement) => {
      let node: HTMLElement | null = el
      while (node && node.scrollHeight <= node.clientHeight) node = node.parentElement
      return node ? node.scrollTop : window.scrollY
    })
  const top = await scrolled()
  await deck.hover()
  await page.mouse.wheel(0, 100)
  await expect(card.getByText('Annonce 3 sur 3')).toBeAttached()
  expect(await scrolled()).toBe(top)
  // Past the last one, a bounce and nothing else.
  await page.mouse.wheel(0, 100)
  await expect(card.getByText('Annonce 3 / 3')).toBeVisible()
  await expect.poll(() => where(frame)).toEqual(place.frame)
  await expect.poll(() => where(active)).toEqual(place.card)
  expect(await scrolled()).toBe(top)
})

test('returning from Documents during a stream recovers the turn without resending', async ({
  page,
  isMobile,
}) => {
  await page.goto('/chat')
  const firstRead = page.waitForResponse(/\/api\/v1\/chats\/[a-f0-9]{32}$/)
  let posts = 0
  let stored = false
  // Keep the real response in transit until we leave. This also ensures the
  // first conversation read predates the write, as on a slow connection.
  await page.route('**/api/v1/chats/*/messages', async (route) => {
    posts++
    await (await firstRead).finished()
    const response = await route.fetch()
    stored = response.ok()
    await page.waitForURL('**/documents')
    await route.abort()
  })
  const question = 'Quelle sélection pour La Ciotat ?'
  await page.getByLabel('Votre message').fill(question)
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect.poll(() => stored).toBe(true)
  await expect(page.getByRole('button', { name: 'Arrêter la réponse' })).toBeVisible()
  const chat = new URL(page.url()).pathname
  const open = page.getByRole('button', { name: 'Déplier la barre latérale' })
  if (isMobile) await open.click()
  await page.getByRole('link', { name: 'Documents', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Documents' })).toBeVisible()
  if (await open.isVisible()) await open.click()
  await page.locator(`a[href="${chat}"]`).click()
  await expect(page.locator('ol[aria-live]').getByText(question, { exact: true })).toBeVisible()
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
  expect(posts).toBe(1)
})

test('a page reloaded during the answer finds what it showed, then the rest', async ({ page }) => {
  let posts = 0
  page.on('request', (r) => {
    if (r.method() === 'POST' && r.url().endsWith('/messages')) posts++
  })
  await page.goto('/chat')
  await page.getByLabel('Votre message').fill('Prends ton temps : une vue mer à La Ciotat ?')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  const answer = page.locator('ol[aria-live]')
  const card = answer.getByRole('group', { name: 'Annonces à La Ciotat' })
  await expect(card).toBeVisible()
  await page.reload()
  // The card and the tools, stored with the end of the answer only, before that end. The
  // general agent holds its words until its figures are checked: none to find yet.
  await expect(card).toBeVisible()
  await expect(answer.getByText('1 appel d’outil')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Arrêter la réponse' })).toBeVisible()
  await expect(answer.getByText(/pour cette fois/)).toBeHidden()
  await expect(answer.getByText(/pour cette fois/)).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('button', { name: 'Arrêter la réponse' })).toBeHidden()
  expect(posts).toBe(1)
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

test('the zone analyst answers with the DVF price chart', async ({ page }) => {
  await page.goto('/agents')
  await openAgent(page, "L'Analyste de zone")
  await page.getByRole('link', { name: "Discuter avec L'Analyste de zone" }).click()
  await page.getByLabel('Votre message').fill('Les prix à Bordeaux ?')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  const chart = page.getByRole('figure', { name: 'Prix médian au m² des appartements, Bordeaux' })
  await expect(chart).toBeVisible()
  await expect(chart.getByText(/T1 2022 à T2 2026/)).toBeVisible()
  const legend = chart.getByRole('list', { name: 'Légende' })
  await expect(legend.getByRole('listitem').first()).toHaveText(
    /Bordeaux\s*4\s025 €\/m²\s*−11 % depuis T1 2022/,
  )
  await chart.getByRole('button', { name: 'Communes voisines' }).click()
  await expect(legend).toContainText('Mérignac')
  await chart.getByText('Voir les données').click()
  await expect(chart.getByRole('table')).toContainText('T2 2026')

  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

/** How far the conversation's own scroller is from its end, in pixels. */
function gapBelow(page: import('@playwright/test').Page) {
  return page.locator('ol[aria-live]').evaluate((ol) => {
    let box = ol.parentElement
    while (box && getComputedStyle(box).overflowY !== 'auto') box = box.parentElement
    return box ? box.scrollHeight - box.scrollTop - box.clientHeight : -1
  })
}

test('the conversation follows the answer down as it is written', async ({ page }) => {
  // A short window: the answer and its card overflow it.
  await page.setViewportSize({ width: 900, height: 480 })
  await page.goto('/chat')
  await page.getByLabel('Votre message').fill('Trouve moi des appartements vus mer à la Ciotat')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  const card = page.getByRole('group', { name: 'Annonces à La Ciotat' })
  await expect(card).toBeVisible()
  await expect.poll(() => gapBelow(page)).toBeLessThanOrEqual(2)
  await expect(page.getByRole('button', { name: 'Aller en bas' })).toBeHidden()
})
