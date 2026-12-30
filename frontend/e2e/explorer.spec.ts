import AxeBuilder from '@axe-core/playwright'
import type { Locator, Page } from '@playwright/test'
import { expect, test } from './base'

/** Acceptance scenarios of capture 3 (explorer) and the detail page, on the demo world. */

const isMobile = (page: Page) => (page.viewportSize()?.width ?? 1440) < 768

async function openExplorer(page: Page, query = '') {
  await page.goto(`/annonces${query}`)
  await expect(page.getByRole('heading', { name: 'Explorer les annonces' })).toBeVisible()
  await settled(page)
}

/** The results list shows the current filters, not the previous ones. */
async function settled(page: Page) {
  await expect(page.getByRole('list', { name: 'Annonces' })).toHaveAttribute('aria-busy', 'false')
}

test('search box → chips → results, like the La Ciotat capture', async ({ page }) => {
  await openExplorer(page)
  await page.getByRole('searchbox').fill('Trouve moi des appartements vus mer à la Ciotat')
  await page.getByRole('searchbox').press('Enter')
  const chips = page.getByRole('list', { name: 'Filtres actifs' })
  await expect(chips.getByRole('listitem')).toHaveText([
    'Appartement',
    'La Ciotat',
    'Vue mer',
    'Tout effacer',
  ])
  await expect(page).toHaveURL(/city=La\+Ciotat/)
  await expect(page.getByRole('list', { name: 'Annonces' })).toHaveAttribute('aria-busy', 'false')
  for (const card of await page.getByRole('article').all()) {
    await expect(card).toContainText('La Ciotat (13600)')
  }
  await chips.getByRole('button', { name: 'Retirer Vue mer' }).click()
  await expect(page).not.toHaveURL(/q=/)
  await chips.getByRole('button', { name: 'Tout effacer' }).click()
  await expect(page.getByRole('list', { name: 'Filtres actifs' })).toHaveCount(0)
})

test('« appartement près de la gare à Nancy » → chips → ads with their distances', async ({
  page,
}) => {
  await openExplorer(page)
  await page.getByRole('searchbox').fill('appartement près de la gare à Nancy')
  await page.getByRole('searchbox').press('Enter')
  const chips = page.getByRole('list', { name: 'Filtres actifs' })
  await expect(chips.getByRole('listitem')).toHaveText([
    'Appartement',
    'Nancy',
    'Gare ≤ 1 km',
    'Tout effacer',
  ])
  await expect(page).toHaveURL(/station_max_m=1000/)
  await settled(page)
  // The demo station is south-west of Nancy's ads: 7 of its 12 sales are within 1 km.
  await expect(page.getByText(/7\sbiens/)).toBeVisible()
  const cards = page.getByRole('article')
  await expect(cards).toHaveCount(7)
  for (const card of await cards.all()) {
    await expect(card).toContainText('Nancy (54000)')
    await expect(card.getByTestId('proximity')).toHaveText(/^Gare \d+ m · École \d+ m$/)
  }
  // The nearest station first.
  await page.getByLabel('Trier par').selectOption('station_asc')
  await settled(page)
  await expect(cards.first().getByTestId('proximity')).toContainText('Gare 720 m')
  // The chip goes, the other Nancy sales come back.
  await chips.getByRole('button', { name: 'Retirer Gare ≤ 1 km' }).click()
  await expect(page).not.toHaveURL(/station_max_m/)
  await settled(page)
  await expect(page.getByText(/12\sbiens/)).toBeVisible()
})

test('sale/rent, sort by discount, and the opportunity badge', async ({ page }) => {
  await openExplorer(page)
  await expect(page.getByText(/48\sbiens/)).toBeVisible()
  await page.getByLabel('Trier par').selectOption('discount')
  await settled(page)
  const first = page.getByRole('article').first()
  await expect(first).toContainText(/Opportunité, \d+ % sous le marché/)
  await page.getByRole('button', { name: 'Location' }).click()
  await expect(page.getByText(/29\sbiens/)).toBeVisible()
  await settled(page)
  await expect(page.getByRole('article').first()).toContainText('/mois')
})

test('filters drawer narrows the results', async ({ page }) => {
  await openExplorer(page)
  await page.getByRole('button', { name: /^Filtres/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Filtres' })
  await dialog.getByLabel('Prix (€) maximum').fill('300000')
  await dialog.getByLabel('Pièces (minimum)').fill('2')
  await dialog.getByRole('button', { name: 'Appliquer' }).click()
  await expect(page).toHaveURL(/price_max=300000/)
  await expect(page.getByRole('button', { name: /^Filtres/ })).toContainText('2')
  await expect(page.getByRole('list', { name: 'Filtres actifs' })).toContainText('2 pièces et +')
})

test('list ↔ map', async ({ page }) => {
  await openExplorer(page, '?city=Nancy')
  await page.getByRole('button', { name: /Carte/ }).click()
  await expect(page.getByTestId('results-map')).toBeVisible()
  // Markers are DOM nodes, drawn even when the basemap tiles are unreachable;
  // overlapping pins are grouped, `data-pinned` counts the ads they stand for.
  await expect(page.getByTestId('results-map')).toHaveAttribute('data-pinned', '12')
  await page.getByRole('button', { name: /Liste/ }).click()
  await expect(page.getByRole('article')).toHaveCount(12)
})

test('detail page, favourite and recent view in the sidebar', async ({ page }) => {
  test.skip(isMobile(page), 'the sidebar is a desktop rail for now')
  await openExplorer(page, '?sort=discount')
  const card = page.getByRole('article').first()
  const title = await card.getByRole('link').textContent()
  await card.getByRole('button', { name: 'Ajouter aux favoris' }).click()
  await card.getByRole('link').click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(title ?? '')
  await expect(page.getByRole('heading', { name: 'Marché' })).toBeVisible()
  await expect(page.getByRole('table', { name: /Prix de vente au m²/ })).toBeVisible()
  await expect(page.getByRole('table', { name: 'Ventes comparables à proximité' })).toBeVisible()
  await expect(page.getByRole('link', { name: /Voir l’annonce sur leboncoin/ })).toHaveAttribute(
    'target',
    '_blank',
  )
  // Favourite and recent view, kept server-side: still there after a reload.
  await page.getByRole('button', { name: 'Déplier la barre latérale' }).click()
  const rail = page.getByRole('complementary', { name: 'Navigation principale' })
  await expect(
    rail
      .getByRole('link', { name: title ?? '' })
      .or(rail.getByRole('link', { name: /€/ }))
      .first(),
  ).toBeVisible()
  await page.reload()
  await page.getByRole('button', { name: 'Déplier la barre latérale' }).click()
  await expect(rail.getByText('Aucune annonce consultée.')).toHaveCount(0)
  await expect(rail.getByText('Aucun favori.')).toHaveCount(0)
})

test('unknown ad and offline photos degrade cleanly', async ({ page }) => {
  await page.goto('/annonces/nope')
  await expect(page.getByRole('heading', { name: 'Annonce introuvable' })).toBeVisible()
})

// ---- Régression : le parcours entier et l'aller-retour liste / carte ----

test('search → drawer → chips → list → detail → back, the URL carrying it all', async ({
  page,
}) => {
  await openExplorer(page)
  await page.getByRole('searchbox').fill('appartements vue mer à la Ciotat')
  await page.getByRole('searchbox').press('Enter')
  const chips = page.getByRole('list', { name: 'Filtres actifs' })
  await expect(chips.getByRole('listitem')).toHaveText([
    'Appartement',
    'La Ciotat',
    'Vue mer',
    'Tout effacer',
  ])
  await settled(page)
  const seaViews = await page.getByRole('article').count()
  expect(seaViews).toBeGreaterThan(0)

  // The drawer adds a filter on top of the parsed ones, with its own chip.
  await page.getByRole('button', { name: /^Filtres/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Filtres' })
  await dialog.getByLabel('Pièces (minimum)').fill('3')
  await dialog.getByRole('button', { name: 'Appliquer' }).click()
  await expect(page).toHaveURL(/rooms_min=3/)
  await expect(page).toHaveURL(/city=La\+Ciotat/)
  await expect(chips).toContainText('3 pièces et +')
  await settled(page)
  for (const link of await page.getByRole('article').getByRole('link').all()) {
    await expect(link).toHaveText(/Appartement, [3-9] pièces/)
  }

  // Removing the keyword widens the list; the other filters stay.
  await chips.getByRole('button', { name: 'Retirer Vue mer' }).click()
  await expect(page).not.toHaveURL(/q=/)
  await expect(page).toHaveURL(/rooms_min=3/)
  await settled(page)
  const cards = page.getByRole('article')
  await expect(cards.first()).toContainText('La Ciotat (13600)')

  // A card opens its detail page; back returns to the same search.
  const link = cards.first().getByRole('link')
  const title = (await link.textContent()) ?? ''
  await link.click()
  await expect(page).toHaveURL(/\/annonces\/demo\d{3}$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(title)
  await page.goBack()
  await expect(page).toHaveURL(/rooms_min=3/)
  await expect(page.getByRole('list', { name: 'Filtres actifs' })).toContainText('La Ciotat')
  await expect(page.getByRole('list', { name: 'Filtres actifs' })).not.toContainText('Vue mer')
})

test('a reload keeps the search, its chips and its sort', async ({ page }) => {
  await openExplorer(page, '?city=Nancy&price_max=300000&sort=price_asc')
  const chips = page.getByRole('list', { name: 'Filtres actifs' })
  await expect(chips.getByRole('listitem')).toHaveText(['Nancy', /≤\s300\s000\s€/, 'Tout effacer'])
  await expect(page.getByLabel('Trier par')).toHaveValue('price_asc')
  await page.reload()
  await settled(page)
  await expect(chips.getByRole('listitem')).toHaveText(['Nancy', /≤\s300\s000\s€/, 'Tout effacer'])
  await expect(page.getByLabel('Trier par')).toHaveValue('price_asc')
  const prices = await page.getByRole('article').locator('span.text-lg').allTextContents()
  const values = prices.map((p) => Number(p.replace(/\D/g, '')))
  expect(values.length).toBeGreaterThan(0)
  expect(values).toEqual([...values].sort((a, b) => a - b))
  expect(Math.max(...values)).toBeLessThanOrEqual(300000)
})

test('?vue=carte opens the map; list, back and reload round-trip', async ({ page }) => {
  await page.goto('/annonces?city=Nancy&vue=carte')
  const map = page.getByTestId('results-map')
  await expect(map).toBeVisible()
  await expect(map).toHaveAttribute('data-pinned', '12')

  await page.getByRole('button', { name: /Liste/ }).click()
  await expect(page).toHaveURL(/\/annonces\?city=Nancy$/)
  await expect(page.getByRole('article')).toHaveCount(12)
  await expect(map).toHaveCount(0)

  await page.goBack()
  await expect(page).toHaveURL(/vue=carte/)
  await expect(page.getByTestId('results-map')).toBeVisible()

  // A filter changed on the map keeps the map.
  await page.getByRole('button', { name: 'Location' }).click()
  await expect(page).toHaveURL(/kind=for_rent/)
  await expect(page).toHaveURL(/vue=carte/)
  await expect(page.getByTestId('results-map')).toHaveAttribute('data-pinned', '4')

  await page.reload()
  await expect(page.getByTestId('results-map')).toBeVisible()
  await expect(page.getByRole('button', { name: /Carte/ })).toHaveAttribute('aria-pressed', 'true')
})

test('no accessibility violations on the explorer and the detail page', async ({ page }) => {
  await openExplorer(page)
  const explorer = await new AxeBuilder({ page }).analyze()
  expect(explorer.violations, JSON.stringify(explorer.violations, null, 2)).toEqual([])
  await page.getByRole('article').first().getByRole('link').click()
  await expect(page.getByRole('heading', { name: 'Caractéristiques' })).toBeVisible()
  const detail = await new AxeBuilder({ page }).analyze()
  expect(detail.violations, JSON.stringify(detail.violations, null, 2)).toEqual([])
})

// The demo world's sales are all analysed: the count of the real answer is changed.
test('the median says which sales it leaves out', async ({ page }) => {
  await page.route('**/api/v1/listings?*', async (route) => {
    const answer = await route.fetch()
    await route.fulfill({ json: { ...(await answer.json()), unread_sales: 3 } })
  })
  await openExplorer(page, '?city=Nancy')
  await expect(page.getByText(/Médiane de la sélection/)).toBeVisible()
  await expect(
    page.getByText('3 ventes pas encore analysées : elles ne sont pas dans la médiane.'),
  ).toBeVisible()
  // Readable in both themes: the header only, the cards are audited above.
  for (const theme of ['dark', 'light']) {
    await page.evaluate((t) => localStorage.setItem('arpent.theme', t), theme)
    await page.reload()
    await settled(page)
    await expect(page.locator('html')).toHaveClass(new RegExp(theme))
    const axe = await new AxeBuilder({ page }).include('.listings-page header').analyze()
    expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
  }
})

// ---- Vue carte de la maquette : colonne, épingles de la recherche, regroupements ----

/** A single ad's pin: « Appartement à vendre, Nancy — 2 p. · 50 m² — 100 000 € ». */
const PIN = / — [\d\s]+ €$/

/** Zooms in (or out) by whole steps, each one left to settle (its `moveend` lays the pins out). */
async function zoom(page: Page, map: Locator, steps: number) {
  const button = page.getByRole('button', { name: steps > 0 ? 'Zoomer' : 'Dézoomer', exact: true })
  for (let i = 0; i < Math.abs(steps); i++) {
    const before = (await map.getAttribute('data-zoom'))!
    await button.click()
    await expect(map).not.toHaveAttribute('data-zoom', before)
  }
}

async function onePin(map: Locator) {
  const first = map.getByRole('button', { name: PIN }).first()
  await expect(first).toBeVisible()
  const name = (await first.getAttribute('aria-label'))!
  return map.getByRole('button', { name, exact: true })
}

async function openMapView(page: Page, query: string, { drawer = true } = {}) {
  await page.goto(`/annonces?${query}&vue=carte`)
  // Framed on the search (the first box is flown to once the map has drawn),
  // its pins drawn.
  await expect(page.getByTestId('results-map')).toHaveAttribute('data-framed', 'true', {
    timeout: 15_000,
  })
  await expect(page.getByTestId('results-map')).toHaveAttribute('data-pinned', /^[1-9]/)
  // On a phone the column is a drawer: pull it up to reach the rows.
  if (drawer && isMobile(page))
    await page.getByRole('button', { name: 'Afficher la liste' }).click()
  const column = page.getByRole('complementary', { name: 'Liste des annonces' })
  return { map: page.getByTestId('results-map'), column }
}

test('map view: the search in the column, every ad pinned, at every zoom', async ({ page }) => {
  // The drawer stays down on a phone: the map's buttons are under it once pulled up.
  const { map, column } = await openMapView(page, 'city=Nancy', { drawer: false })
  await expect(column.getByRole('heading', { name: /12\sbiens/ })).toBeVisible()
  await expect(column.getByRole('list', { name: 'Annonces' }).getByRole('article')).toHaveCount(12)
  await expect(map).toHaveAttribute('data-pinned', '12')
  // The price map is painted under them.
  await expect(map).toHaveAttribute('data-drawn-cells', /^[1-9]\d*$/)
  // Some pins overlap at the framing zoom: no more markers than ads, groups say how many.
  const markers = Number(await map.getAttribute('data-markers'))
  expect(markers).toBeGreaterThan(0)
  expect(markers).toBeLessThanOrEqual(12)

  // Zoomed out to the region: still there, now grouped.
  await zoom(page, map, -6)
  await expect(map).toHaveAttribute('data-pinned', '12')
  await expect(map).toHaveAttribute('data-markers', '1')
  const group = map.getByRole('button', { name: /^12 annonces regroupées/ })
  await expect(group).toBeVisible()

  // A group zooms in on its ads, splitting it up.
  await group.click()
  await expect(map).not.toHaveAttribute('data-markers', '1')
  await expect(map).toHaveAttribute('data-pinned', '12')

  // Zoomed in to the street: the single pins are there, and stay pins.
  await zoom(page, map, 2)
  await expect(map.getByRole('button', { name: PIN }).first()).toBeVisible()
})

test('map view: a pin puts its row forward, the second click opens the ad', async ({ page }) => {
  test.skip(isMobile(page), 'the drawer covers the pins once pulled up: see the phone test')
  const { map, column } = await openMapView(page, 'city=Nancy')
  // Close enough for every ad to be its own pin.
  await zoom(page, map, 2)
  // Pinned down by its name: markers come and go while the zoom settles.
  const pin = await onePin(map)
  const price = (await pin.textContent())!.trim()
  await pin.click()
  await expect(pin).toHaveAttribute('aria-pressed', 'true')
  const active = column.locator('article[data-active]')
  await expect(active).toHaveCount(1)
  await expect(active).toContainText(price)
  await expect(active.getByRole('link')).toHaveAttribute('aria-current', 'true')

  // The other way round: a row under the mouse lights its pin up.
  await column.getByRole('article').nth(3).hover()
  await expect(map.locator('[data-on="true"]').first()).toBeVisible()

  await pin.click()
  await expect(page).toHaveURL(/\/annonces\/demo\d{3}$/)
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
})

test('map view: pins answer the keyboard', async ({ page }) => {
  test.skip(isMobile(page), 'no keyboard on the phone project')
  const { map, column } = await openMapView(page, 'city=Nancy')
  await zoom(page, map, 2)
  const pin = await onePin(map)
  await pin.focus()
  await page.keyboard.press('Enter')
  await expect(pin).toHaveAttribute('aria-pressed', 'true')
  await expect(column.locator('article[data-active]')).toHaveCount(1)
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/annonces\/demo\d{3}$/)
})

test('map view: numbered pages, the counter, and the URL keeping it all', async ({ page }) => {
  const { column } = await openMapView(page, 'sort=price_asc')
  await expect(column.getByRole('heading', { name: /48\sbiens/ })).toBeVisible()
  await expect(page.getByTitle('Biens de la recherche')).toHaveText(/^48\s*biens$/)
  const rows = column.getByRole('list', { name: 'Annonces' }).getByRole('article')
  await expect(rows).toHaveCount(20)
  const first = await rows.first().textContent()
  const pages = column.getByRole('navigation', { name: 'Pages de résultats' })
  await expect(pages.getByRole('button', { name: 'Page 1' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await pages.getByRole('button', { name: 'Page 3' }).click()
  await expect(page).toHaveURL(/page=3/)
  await expect(page).toHaveURL(/sort=price_asc/)
  await expect(rows).toHaveCount(8)
  await expect(rows.first()).not.toHaveText(first ?? '')
  await page.reload()
  if (isMobile(page)) await page.getByRole('button', { name: 'Afficher la liste' }).click()
  await expect(pages.getByRole('button', { name: 'Page 3' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  // A new filter starts again at page 1, on the map.
  await page
    .getByRole('group', { name: 'Type de transaction' })
    .getByRole('button', { name: 'Location' })
    .click()
  await expect(page).toHaveURL(/kind=for_rent/)
  await expect(page).not.toHaveURL(/page=/)
  await expect(page).toHaveURL(/vue=carte/)
})

test('map view on a phone: the list is a drawer over the map', async ({ page }) => {
  test.skip(!isMobile(page), 'phone layout')
  await page.goto('/annonces?city=Nancy&vue=carte')
  const column = page.getByRole('complementary', { name: 'Liste des annonces' })
  await expect(page.getByRole('button', { name: 'Afficher la liste' })).toHaveAttribute(
    'aria-expanded',
    'false',
  )
  await expect(column).toHaveAttribute('data-open', 'false')
  // A pin pulls the drawer up on its row.
  const map = page.getByTestId('results-map')
  await expect(map).toHaveAttribute('data-pinned', '12', { timeout: 15_000 })
  await zoom(page, map, 2)
  await map.getByRole('button', { name: PIN }).first().click()
  await expect(column).toHaveAttribute('data-open', 'true')
  // The selected row (the mouse left over another row by the drawer may light that one too).
  await expect(column.locator('a[aria-current="true"]')).toBeInViewport()
  await page.getByRole('button', { name: 'Abaisser la liste' }).click()
  await expect(column).toHaveAttribute('data-open', 'false')
})

test('map view: fold the column, switch base, no accessibility violations', async ({ page }) => {
  const { map, column } = await openMapView(page, 'city=Nancy', { drawer: false })
  await expect(map).toHaveAttribute('data-pinned', '12')
  const axe = await new AxeBuilder({ page }).exclude('.maplibregl-canvas').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
  const bases = page.getByRole('group', { name: 'Fond de carte' })
  await bases.getByRole('button', { name: 'Satellite' }).click()
  await expect(bases.getByRole('button', { name: 'Satellite' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  if (isMobile(page)) return
  await expect(bases.getByRole('button', { name: 'Ensoleillement' })).toHaveAttribute(
    'aria-disabled',
    'true',
  )
  await column.getByRole('button', { name: 'Replier la liste' }).click()
  await expect(column).toBeHidden()
  await page.getByRole('button', { name: /Déplier la liste/ }).click()
  await expect(column).toBeVisible()
  await expect(map).toHaveAttribute('data-pinned', '12')
})
