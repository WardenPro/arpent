import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './base'

/**
 * A purchase followed from the heart to the comparison (`/favoris`). Every spec
 * shares one account, and the two projects run together: each follows its own
 * ads, and takes them out of the favourites when it is done.
 */
const ADS = {
  desktop: ['demo001', 'demo003'],
  mobile: ['demo005', 'demo007'],
} as const

const axe = async (page: Page) =>
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])

/** What the page itself sends to the API, with the session's token. */
async function api(page: Page, method: 'PUT' | 'DELETE', id: string) {
  const { csrf_token } = (await (await page.request.get('/api/v1/me')).json()) as {
    csrf_token: string
  }
  const sent = await page.request.fetch(`/api/v1/me/favorites/${id}`, {
    method,
    headers: { 'X-CSRF-Token': csrf_token },
    data: method === 'PUT' ? { id, title: `Bien ${id}`, kind: 'for_sale' } : undefined,
  })
  expect(sent.ok()).toBe(true)
}

test('a favourite is followed, compared, then removed after a question', async ({ page }, {
  project,
}) => {
  const [first, second] = ADS[project.name as keyof typeof ADS]
  const card = (id: string) =>
    page.getByRole('article').filter({ has: page.locator(`a[href="/annonces/${id}"]`) })
  try {
    // From the ad: the heart, then its stage and a note, saved by themselves.
    await page.goto(`/annonces/${first}`)
    await page.getByRole('button', { name: 'Ajouter aux favoris' }).first().click()
    const block = page.getByRole('region', { name: 'Suivi de ce favori' })
    await block.getByRole('combobox', { name: /^Étape/ }).selectOption({ label: 'Visite' })
    await block.getByRole('button', { name: /^Ajouter un suivi/ }).click()
    await block.getByLabel('Note, visible de vous seul').fill('Demander les charges')
    await block.getByLabel('Visite').fill('2027-01-09T14:30')
    await expect(block.getByText('Enregistré', { exact: true })).toBeVisible()
    await api(page, 'PUT', second)

    // The page has them both, at their stage, as the server kept them.
    await page.goto('/favoris?etape=visit')
    await expect(card(first)).toContainText('Demander les charges')
    await expect(card(first)).toContainText(/sam\. 9 janv\. 2027.*14:30/)
    await expect(card(second)).toHaveCount(0)
    await page.getByRole('button', { name: /^Toutes/ }).click()
    await axe(page)

    await card(first)
      .getByRole('checkbox', { name: /^Comparer/ })
      .check()
    await card(second)
      .getByRole('checkbox', { name: /^Comparer/ })
      .check()
    await page.getByRole('link', { name: 'Comparer', exact: true }).click()

    // Side by side, at an address that opens the same comparison again.
    await expect(page).toHaveURL(new RegExp(`/favoris/comparer\\?biens=${first},${second}$`))
    await page.reload()
    const line = (name: RegExp) =>
      page.getByRole('row').filter({ has: page.getByRole('rowheader', { name }) })
    await expect(page.getByRole('columnheader')).toHaveCount(2)
    await expect(
      line(/^Mensualité/)
        .getByRole('cell')
        .first(),
    ).toContainText('€/mois')
    await expect(line(/^Gare/).getByRole('cell').first()).toContainText(/\d (k?m)/)
    await expect(line(/^Votre note/)).toContainText('Demander les charges')
    // The page itself never scrolls sideways: the table does.
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true)
    await axe(page)

    // Taking out what one wrote on is asked first.
    await page.goto('/favoris')
    await card(first).getByRole('button', { name: 'Retirer des favoris' }).click()
    const ask = page.getByRole('dialog', { name: 'Retirer ce favori ?' })
    await axe(page)
    await ask.getByRole('button', { name: 'Garder' }).click()
    await expect(card(first)).toBeVisible()
    await card(first).getByRole('button', { name: 'Retirer des favoris' }).click()
    await ask.getByRole('button', { name: 'Retirer et supprimer' }).click()
    await expect(card(first)).toHaveCount(0)
    // Nothing written on the other one: it goes at once.
    await card(second).getByRole('button', { name: 'Retirer des favoris' }).click()
    await expect(ask).toHaveCount(0)
    await expect(card(second)).toHaveCount(0)
  } finally {
    for (const id of [first, second]) await api(page, 'DELETE', id)
  }
})
