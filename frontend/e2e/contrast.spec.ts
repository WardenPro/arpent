import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { openAgent } from './agents'
import { expect, test } from './base'

/**
 * The light theme's colours against axe (WCAG AA, 4.5:1 for text). The other
 * specs run axe in the default, dark theme: without these, a colour that only
 * fails on white goes unseen. « Ouvrir » failed in both, and no other spec gets
 * an answered schedule on screen: it is checked in both here.
 */
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('arpent.theme', 'light'))
})

async function accessible(page: Page, part?: string, theme = 'light') {
  await expect(page.locator('html')).toHaveClass(new RegExp(`\\b${theme}\\b`))
  const axe = new AxeBuilder({ page }).exclude('.maplibregl-canvas')
  if (part) axe.include(part)
  const { violations } = await axe.analyze()
  expect(violations, JSON.stringify(violations, null, 2)).toEqual([])
}

test('light theme: the green pills of the explorer cards', async ({ page }) => {
  await page.goto('/annonces?city=Nancy&kind=for_sale')
  await expect(page.getByText('Nouvelle annonce').first()).toBeVisible()
  await expect(page.getByText(/Opportunité, \d+ % sous le marché/).first()).toBeVisible()
  await accessible(page)
})

test('light theme: the pressed buttons of the map view', async ({ page }) => {
  await page.goto('/annonces?city=Nancy&kind=for_sale&vue=carte')
  await expect(page.getByTestId('results-map')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Vente' })).toHaveAttribute('aria-pressed', 'true')
  await accessible(page)
})

test('light theme: the ad page', async ({ page }) => {
  await page.goto('/annonces/demo011')
  await expect(page.getByRole('heading', { name: 'Marché' })).toBeVisible()
  await expect(page.getByText('Rien de recensé').first()).toBeVisible()
  await accessible(page)
})

test('light theme: the deck of ads in an answer', async ({ page }) => {
  await page.goto('/chat')
  await page.getByLabel('Votre message').fill('Trouve moi des appartements vus mer à la Ciotat')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
  const card = page.getByRole('group', { name: 'Annonces à La Ciotat' })
  await expect(card.getByText('Le meilleur choix')).toBeVisible()
  await accessible(page)
})

test('light theme: a chosen answer in the search form', async ({ page }) => {
  await page.goto('/agents')
  await openAgent(page, "Le Chasseur d'affaires")
  await page.getByRole('link', { name: "Discuter avec Le Chasseur d'affaires" }).click()
  await page.getByLabel('Votre message').fill('Cherche-moi un appartement')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  const card = page.getByRole('group', { name: "Votre recherche d'appartement" })
  await expect(card.getByRole('radio', { name: 'Appartement' })).toBeChecked()
  await expect(page.getByText(/il me manque la zone et le budget/)).toBeVisible()
  await accessible(page, '[role=group][aria-label^="Votre recherche"]')
})

test('light theme: the negative amounts of a cash-flow card', async ({ page }) => {
  await page.goto('/agents')
  await openAgent(page, 'Le Conseiller budget')
  await page.getByRole('link', { name: 'Discuter avec Le Conseiller budget' }).click()
  await page.getByLabel('Votre message').fill('Quel cash-flow pour ces deux F2 ?')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  const card = page.getByRole('group', { name: 'Cash-flow des deux F2' })
  await expect(card.getByRole('article')).toHaveCount(2)
  const flat = card.getByRole('article', { name: 'F2 31 m², La Ciotat' })
  await flat.getByRole('button').click()
  await flat.getByRole('button', { name: /^Détails/ }).click()
  await expect(flat.getByRole('row')).toHaveCount(5)
  await expect(card.getByText(/^−\d/).first()).toBeVisible()
  await accessible(page)
})

test('light theme: an error message of the search form', async ({ page }) => {
  await page.goto('/agents')
  await openAgent(page, "Le Chasseur d'affaires")
  await page.getByRole('link', { name: "Discuter avec Le Chasseur d'affaires" }).click()
  await page.getByLabel('Votre message').fill('Cherche-moi un appartement')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  const card = page.getByRole('group', { name: "Votre recherche d'appartement" })
  await card.getByLabel('Budget max (€)').fill('beaucoup')
  await card.getByRole('button', { name: 'Lancer la recherche' }).click()
  await expect(card.getByLabel('Budget max (€)')).toHaveAttribute('aria-invalid', 'true')
  await accessible(page, '[role=group][aria-label^="Votre recherche"]')
})

for (const theme of ['light', 'dark']) {
  test(`${theme} theme: the link to the answer of a scheduled question`, async ({ page }, info) => {
    await page.addInitScript((t) => localStorage.setItem('arpent.theme', t), theme)
    // The demo stack runs no worker: one answered occurrence, as the API would list it.
    await page.route('**/api/v1/schedules/*/runs', (route) =>
      route.fulfill({
        json: [
          {
            id: 'a'.repeat(32),
            chat_id: 'b'.repeat(32),
            question: 'Point',
            status: 'done',
            created_at: 1_800_000_000,
            scheduled_for: 1_800_000_000,
          },
        ],
      }),
    )
    // Projects run in parallel on one demo account: a question of its own.
    const question = `Contraste ${theme} ${info.project.name} ${Date.now()}`
    await page.goto('/agents')
    await page.getByRole('button', { name: 'Nouvelle planification' }).click()
    const dialog = page.getByRole('dialog', { name: 'Nouvelle planification' })
    await dialog.getByLabel('Question').fill(question)
    await dialog.getByRole('button', { name: 'Planifier' }).click()
    await expect(dialog).toBeHidden()
    const item = page.getByRole('listitem').filter({ hasText: question })
    await item.getByRole('button', { name: 'Voir les réponses' }).click()
    await expect(item.getByRole('link', { name: /^Ouvrir la réponse/ })).toBeVisible()
    await accessible(page, '[aria-label^="Réponses"]', theme)
    page.once('dialog', (d) => void d.accept())
    await item.getByRole('button', { name: 'Supprimer' }).click()
    await expect(page.getByText(question)).toHaveCount(0)
  })
}
