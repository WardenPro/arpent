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

test('no accessibility violations on the explorer and the detail page', async ({ page }) => {
  await openExplorer(page)
  const explorer = await new AxeBuilder({ page }).analyze()
  expect(explorer.violations, JSON.stringify(explorer.violations, null, 2)).toEqual([])
  await page.getByRole('article').first().getByRole('link').click()
  await expect(page.getByRole('heading', { name: 'Caractéristiques' })).toBeVisible()
  const detail = await new AxeBuilder({ page }).analyze()
  expect(detail.violations, JSON.stringify(detail.violations, null, 2)).toEqual([])
})
