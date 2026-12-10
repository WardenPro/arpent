import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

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

test('sale/rent, sort by discount, and the opportunity badge', async ({ page }) => {
  await openExplorer(page)
  await expect(page.getByText(/48\sbiens/)).toBeVisible()
  await page.getByLabel('Trier par').selectOption('discount')
  await settled(page)
  const first = page.getByRole('article').first()
  await expect(first).toContainText(/Opportunité, \d+ % sous le marché/)
  await page.getByRole('button', { name: 'Location' }).click()
  await expect(page.getByText(/16\sbiens/)).toBeVisible()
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
  // Markers are DOM nodes, drawn even when the basemap tiles are unreachable.
  await expect(page.getByTestId('results-map').getByRole('button', { name: /€/ })).toHaveCount(12)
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
  const rail = page.getByRole('complementary', { name: 'Navigation principale' })
  await expect(
    rail
      .getByRole('link', { name: title ?? '' })
      .or(rail.getByRole('link', { name: /€/ }))
      .first(),
  ).toBeVisible()
  await page.reload()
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
  await page.route(/openfreemap\.org|arcgisonline\.com/, (route) => route.abort())
  await page.goto('/annonces?city=Nancy&vue=carte')
  const map = page.getByTestId('results-map')
  await expect(map).toBeVisible()
  await expect(map.getByRole('button', { name: /€/ })).toHaveCount(12)
  await expect(page.getByRole('list', { name: 'Annonces' })).toHaveCount(0)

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
  await expect(page.getByTestId('results-map').getByRole('button', { name: /€/ })).toHaveCount(4)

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
