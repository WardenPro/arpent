import { expect, type Page } from '@playwright/test'

/** Picks an agent in the list: the detail beside it (on a phone, instead of it) shows it. */
export async function openAgent(page: Page, name: string) {
  await page
    .getByRole('navigation', { name: 'Liste des agents' })
    .getByRole('button', { name })
    .click()
  await expect(page.getByRole('article', { name })).toBeVisible()
}
